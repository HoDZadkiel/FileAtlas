"""掃描佇列與全量掃描策略（service 的 trigger_scan 與 worker 的排程共用）。

觸發只負責排入佇列；全量掃描真正何時執行由 worker 依 target 的 full_policy 決定：
- 距上次成功的全量未滿 min_interval_hours：改做增量（索引仍會更新，只是不重讀所有內容）
- 不在 window 時段內：狀態改為 deferred，時段開始後才執行；期間增量掃描照常進行
人工以 `fileatlas scan --full` 立即執行的全量不受策略限制。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.config import FullScanPolicy
from fileatlas.store.models import ScanRun, utcnow
from fileatlas.store.notify import notify_work
from fileatlas.surveyor.lease import release_interrupted_scans

PENDING = ("queued", "running", "deferred")


@dataclass(frozen=True, slots=True)
class Enqueued:
    run: ScanRun
    already_pending: bool


def enqueue(s: Session, target_id: int, trigger: str, full: bool = False) -> Enqueued:
    """排入一次掃描並 commit；已有可涵蓋這次請求的排程就直接回傳那筆。全量涵蓋增量，反之不然。"""
    release_interrupted_scans(s, target_id)  # 已中斷的 running 不能算「已有排程」
    pending = s.scalars(
        select(ScanRun).where(ScanRun.target_id == target_id, ScanRun.status.in_(PENDING)).order_by(ScanRun.id)
    ).all()
    queued = next((r for r in pending if r.status == "queued"), None)
    running = next((r for r in pending if r.status == "running"), None)
    if full:
        existing = next((r for r in pending if r.mode == "full"), None)
        if existing is not None:
            return Enqueued(existing, True)
        if queued is not None:  # 排隊中的增量直接升級
            queued.mode = "full"
            notify_work(s)
            s.commit()
            return Enqueued(queued, True)
    else:
        existing = queued or running  # 延後中的全量不涵蓋增量：增量照常排
        if existing is not None:
            return Enqueued(existing, True)
    run = ScanRun(target_id=target_id, trigger=trigger, mode="full" if full else "incremental",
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


def describe(policy: FullScanPolicy) -> str:
    parts = []
    if policy.window:
        parts.append(f"只在 {policy.window}（worker 當地時間）執行，時段外延後")
    if policy.min_interval_hours > 0:
        parts.append(f"距上次全量未滿 {policy.min_interval_hours:g} 小時則改做增量")
    return "全量掃描依策略執行：" + ("；".join(parts) if parts else "無限制，下一次輪詢即執行")
