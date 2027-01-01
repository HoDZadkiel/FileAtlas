"""掃描佇列與全量掃描策略（service 的 trigger_scan 與 worker 的排程共用）。

掃描有三種（D63），後面的涵蓋前面的：list 只列清單，不讀檔案內容；incremental 列清單並讀新增與變更的檔案；
full 重讀所有檔案內容。

觸發只負責排入佇列；全量掃描真正何時執行由 worker 依 target 的 full_policy 決定：
- 距上次成功的全量未滿 min_interval_hours：改做增量（索引仍會更新，只是不重讀所有內容）
- 不在 window 時段內：狀態改為 deferred，時段開始後才執行；期間增量掃描照常進行
人工以 `fileatlas scan --full` 立即執行的全量不受策略限制。
策略在每次輪詢與掃描真正開始時各判斷一次；開始時的判斷與狀態變更在同一個交易內（lock_target），
排隊期間才升級成全量的也不會略過。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from fileatlas.config import FullScanPolicy
from fileatlas.store.models import ScanRun, ScanTarget, utcnow
from fileatlas.store.notify import notify_work
from fileatlas.surveyor.lease import release_interrupted_scans

PENDING = ("queued", "running", "deferred")
SCAN_MODES = ("list", "incremental", "full")  # 由輕到重
# 使用者不是在等結果的掃描：讀檔案內容時，電腦有人在用（或無法判斷）就限速，見 surveyor/content.py
BACKGROUND_TRIGGERS = ("agent", "catchup")


def covers(mode: str, wanted: str) -> bool:
    return SCAN_MODES.index(mode) >= SCAN_MODES.index(wanted)


@dataclass(frozen=True, slots=True)
class Enqueued:
    run: ScanRun
    already_pending: bool


def lock_target(s: Session, target_id: int) -> None:
    """到 commit 之前，同一個 target 的排程只有一個交易能讀取並變更。不改變內容的 UPDATE：SQLite 因此先取得寫入鎖，
    PostgreSQL 只鎖住這一列，而且不擋掃描寫入 entries 時的外鍵檢查（SELECT FOR UPDATE 會）。"""
    s.execute(update(ScanTarget).where(ScanTarget.id == target_id).values(enabled=ScanTarget.enabled)
              .execution_options(synchronize_session=False))


def enqueue(s: Session, target_id: int, trigger: str, full: bool = False, mode: str | None = None) -> Enqueued:
    """排入一次掃描並 commit；已有可涵蓋這次請求的排程就直接回傳那筆，排隊中而較輕的直接升級。
    沒有給 mode 時依 full 決定是全量或增量。"""
    mode = mode or ("full" if full else "incremental")
    release_interrupted_scans(s, target_id)  # 已中斷的 running 不能算「已有排程」
    lock_target(s, target_id)  # 查詢與新增之間不能有別的請求也看到「沒有排程」而重複排入
    pending = s.scalars(
        select(ScanRun).where(ScanRun.target_id == target_id, ScanRun.status.in_(PENDING)).order_by(ScanRun.id)
        .execution_options(populate_existing=True)
    ).all()
    queued = next((r for r in pending if r.status == "queued"), None)
    running = next((r for r in pending if r.status == "running"), None)
    if queued is not None and queued.trigger in BACKGROUND_TRIGGERS and trigger not in BACKGROUND_TRIGGERS:
        queued.trigger = trigger  # 使用者自己也要掃描：不再當成背景工作限速
    if mode == "full":
        existing = next((r for r in pending if r.mode == "full"), None)
        if existing is not None:
            s.commit()
            return Enqueued(existing, True)
        if queued is not None:  # 排隊中較輕的直接升級
            queued.mode = "full"
            notify_work(s)
            s.commit()
            return Enqueued(queued, True)
    else:
        # 延後中的全量不涵蓋其他兩種：照常排。已經在執行的只列清單不能升級，另外排一筆
        existing = queued or (running if running is not None and covers(running.mode, mode) else None)
        if existing is not None:
            if not covers(existing.mode, mode):
                existing.mode = mode
            s.commit()
            return Enqueued(existing, True)
    run = ScanRun(target_id=target_id, trigger=trigger, mode=mode,
                  status="queued", queued_at=utcnow())
    s.add(run)
    notify_work(s)
    s.commit()
    return Enqueued(run, False)


def parse_window(window: str) -> tuple[time, time]:
    start, _, end = window.partition("-")
    return time.fromisoformat(start.strip()), time.fromisoformat(end.strip())


def in_window(window: str | None, now_local: datetime) -> bool:
    if window is None:
        return True
    start, end = parse_window(window)
    t = now_local.time()
    return start <= t < end if start <= end else (t >= start or t < end)  # 跨午夜，例如 22:00-06:00


def last_full_finished(s: Session, target_id: int) -> datetime | None:
    return s.scalar(
        select(ScanRun.finished_at)
        .where(ScanRun.target_id == target_id, ScanRun.mode == "full",
               ScanRun.status.in_(["succeeded", "suspicious"]))
        .order_by(ScanRun.finished_at.desc()).limit(1)
    )


def decide_full(policy: FullScanPolicy, last_full: datetime | None, now: datetime,
                now_local: datetime) -> tuple[str, str | None]:
    """回傳 (決定, 說明)。決定為 run / downgrade / defer。"""
    if last_full is not None and policy.min_interval_hours > 0:
        if last_full.tzinfo is None:
            last_full = last_full.replace(tzinfo=now.tzinfo)
        elapsed = now - last_full
        if elapsed < timedelta(hours=policy.min_interval_hours):
            hours = elapsed.total_seconds() / 3600
            return "downgrade", (f"全量請求改為增量：距上次全量 {hours:.1f} 小時，"
                                 f"未達策略 {policy.min_interval_hours:g} 小時")
    if not in_window(policy.window, now_local):
        return "defer", f"全量掃描延後到允許時段 {policy.window} 執行"
    return "run", None


def apply_full_policy(s: Session, run: ScanRun, policy: FullScanPolicy, now: datetime, now_local: datetime) -> None:
    """依策略更新一筆排隊中或延後中的全量掃描：執行、延後或改做增量（不 commit）。"""
    decision, note = decide_full(policy, last_full_finished(s, run.target_id), now, now_local)
    if decision == "run":
        run.status = "queued"
    elif decision == "defer":
        run.status, run.notes = "deferred", note
    else:
        other = s.scalar(select(ScanRun.id).where(
            ScanRun.target_id == run.target_id, ScanRun.status == "queued", ScanRun.id != run.id,
            ScanRun.mode != "list"))
        if other is not None:  # 已有增量在排隊，這筆就不必再跑
            run.status, run.finished_at, run.notes = "skipped", now, note
        else:
            run.mode, run.status, run.notes = "incremental", "queued", note


def describe(policy: FullScanPolicy) -> str:
    parts = []
    if policy.window:
        parts.append(f"只在 {policy.window}（worker 當地時間）執行，時段外延後")
    if policy.min_interval_hours > 0:
        parts.append(f"距上次全量未滿 {policy.min_interval_hours:g} 小時則改做增量")
    return "全量掃描依策略執行：" + ("；".join(parts) if parts else "無限制，下一次輪詢即執行")
