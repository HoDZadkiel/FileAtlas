"""Worker：Scheduler + Surveyor + Executor。

- 依各 target 的 cron（增量）與 full_cron（全量）把掃描放進佇列（只寫 DB）
- 錯過排程（電腦關機或睡眠）時補掃一次，只列清單；檔案內容在電腦閒置時分批補讀（D63）
- 定期 tick：先依 full_policy 決定全量掃描執行、延後或改做增量，再依序處理排隊中的掃描與已核准的 Plan；
  每天一次依各 target 的 history_days 清除過期的變更歷史（D10），並依 audit_days 清除過期的 audit_log（D40）
所有實際工作都在同一個 tick 內依序執行，同一時間只會有一個掃描或 Plan 在動檔案系統。
同一個資料庫只能有一個 worker：start() 先取得租約（surveyor/lease.py），執行中每 30 秒續約。
tick 在獨立的執行緒中循環：每 poll_seconds 一次，或被喚醒時立即執行——worker 自己排入掃描時，
以及 PostgreSQL 收到 NOTIFY（其他行程排入掃描或核准 Plan，store/notify.py）時。
給了設定檔位置時，每次 tick 與每次執行掃描、Plan 前檢查它有沒有被改過，有就套用新的 targets（D45）；其他設定要重新啟動。
掃描可能跑很久：另外每 poll_seconds 檢查一次，把 targets 同步進資料庫，查詢的權限上限立刻生效；進行中的掃描仍用開始時的設定。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings, config_digest, load_checked, unknown_keys
from fileatlas.executor.runner import Executor, ExecutorError
from fileatlas.metrics import HISTORY_PRUNED, PLAN_EXECUTIONS, SCAN_DURATION
from fileatlas.platform.activity import Activity
from fileatlas.services.freshness import baseline, next_due
from fileatlas.services.shaping import visible
from fileatlas.store.audit import prune_audit
from fileatlas.store.history import prune_history
from fileatlas.store.models import Plan, ScanRun, ScanTarget, utcnow
from fileatlas.store.notify import WorkListener, is_postgres
from fileatlas.store.targets import sync_targets
from fileatlas.surveyor import lease
from fileatlas.surveyor.content import ContentReader
from fileatlas.surveyor.queue import apply_full_policy, enqueue
from fileatlas.surveyor.runner import ScanRunner

log = logging.getLogger("fileatlas.worker")

HISTORY_PRUNE_INTERVAL = timedelta(days=1)
# 補掃：開機或從睡眠醒來後先等一下，讓網路磁碟連線、使用者把要用的程式開完；排程也要已經過了這麼久
SETTLE = timedelta(minutes=10)
WOKE_AFTER = timedelta(minutes=5)  # 兩次 tick 隔這麼久，當成電腦剛從睡眠醒來


class Worker:
    def __init__(self, sf: sessionmaker[Session], settings: Settings, config: Path | None = None) -> None:
        self._sf = sf
        self._settings = settings
        self._config = config
        self._config_seen: str | None = None  # 已同步進資料庫（或已回報錯誤）的設定檔內容；None = 還沒檢查過
        self._config_lock = threading.Lock()
        self._new_settings: Settings | None = None  # 讀到了、還沒套用到 scanner 與 executor 的設定
        self._scheduler: BackgroundScheduler | None = None  # 有排 cron 時才有值
        self.activity = Activity()  # 電腦有沒有人在用；掃描與補讀共用同一個判斷結果
        self._scanner = ScanRunner(sf, settings, self.activity)
        self._content = ContentReader(sf, settings, self.activity)
        self.background = False  # 補掃與補讀內容：只有常駐模式做，臨時模式與測試直接呼叫 tick 時不做
        self._settled_at: datetime | None = None  # 這個時間之後才補掃
        self._ticked_at: datetime | None = None
        self._executor = Executor(sf, settings)
        self.tz: tzinfo | None = None  # 全量時段的時區；None = worker 所在系統的時區
        self._pruned_at: datetime | None = None  # 上次清除變更歷史的時間；None = 啟動後還沒做過
        self._holder: str | None = None  # 持有的租約；None = 沒有用 start() 啟動（例如測試直接呼叫 tick）
        self._lease_lost = False
        self._wake = threading.Event()  # 有新工作：不等輪詢間隔，立即 tick
        self._stopping = threading.Event()
        self._loop_thread: threading.Thread | None = None
        self._listener: WorkListener | None = None

    def reload_targets(self) -> bool:
        """設定檔有改就套用新的 targets，回傳是否有套用。scanner 與 executor 用的是同一個 settings 物件，
        只在 tick 的執行緒內更換，所以不會在做到一半時換設定。檔案有錯誤時沿用先前的設定。"""
        try:
            self.sync_config()
        finally:  # 就算寫資料庫失敗，調低的權限也要生效
            new, self._new_settings = self._new_settings, None
            if new is not None:
                self._settings.targets = new.targets
        if new is None:
            return False
        self._schedule_crons()
        return True

    def sync_config(self) -> None:
        """設定檔有改就把新的 targets 同步進資料庫：查詢依資料庫判斷權限，掃描進行中也立刻生效。
        可在任何執行緒呼叫；scanner 與 executor 用的設定由 reload_targets 更換。"""
        if self._config is None or self._lease_lost:
            return
        with self._config_lock:
            try:
                digest = config_digest(self._config)
                if digest is None or digest == self._config_seen:
                    return
                new = load_checked(self._config)
            except (OSError, ValueError) as exc:
                log.error("設定檔有錯誤，沿用先前的設定：%s", exc)
                if not isinstance(exc, OSError):
                    self._config_seen = digest  # 同一份錯誤的內容只記一次
                return
            if unknown := unknown_keys(self._config):
                log.warning("設定檔有不認得的欄位，已略過並使用預設值：%s", "、".join(unknown))
            self._new_settings = new
            with self._sf() as s:
                r = sync_targets(s, new)
            self._config_seen = digest
        if r.created or r.updated or r.disabled:
            log.info("已套用新的設定：新增 %s｜更新 %s｜停用 %s", r.created or "-", r.updated or "-", r.disabled or "-")

    def _schedule_crons(self) -> None:
        sched = self._scheduler
        if sched is None:
            return
        for job in sched.get_jobs():
            if job.id.startswith("cron"):
                job.remove()
        for t in self._settings.targets:
            if t.enabled:
                sched.add_job(self.enqueue_scan, CronTrigger.from_crontab(t.cron), args=[t.name],
                              id=f"cron:{t.name}", coalesce=True, max_instances=1)
                if t.full_cron:
                    sched.add_job(self.enqueue_scan, CronTrigger.from_crontab(t.full_cron), args=[t.name],
                                  kwargs={"full": True}, id=f"cron-full:{t.name}", coalesce=True, max_instances=1)

    def enqueue_scan(self, target_name: str, trigger: str = "cron", full: bool = False) -> int | None:
        """把掃描放進佇列；已有可涵蓋的排程就不重複放（規則見 surveyor/queue.py）。"""
        with self._sf() as s:
            t = s.scalar(select(ScanTarget).where(ScanTarget.name == target_name, ScanTarget.enabled.is_(True)))
            if t is None:
                return None
            run_id = enqueue(s, t.id, trigger, full).run.id
        self._wake.set()
        return run_id

    def apply_full_policy(self, now: datetime | None = None) -> None:
        """排隊中與延後中的全量掃描：依 target 的 full_policy 決定執行、延後或改做增量。"""
        now = now or utcnow()
        now_local = now.astimezone(self.tz)
        cfgs = {t.name: t for t in self._settings.targets}
        with self._sf() as s:
            rows = s.execute(
                select(ScanRun, ScanTarget.name).join(ScanTarget)
                .where(ScanRun.mode == "full", ScanRun.status.in_(["queued", "deferred"])).order_by(ScanRun.id)
            ).all()
            for run, name in rows:
                cfg = cfgs.get(name)
                if cfg is None:
                    continue  # tick 會把它標成 failed
                apply_full_policy(s, run, cfg.full_policy, now, now_local)
            s.commit()

    def tick(self, now: datetime | None = None) -> dict:
        """處理所有排隊中的掃描，再處理所有已核准的 Plan。回傳處理數量。"""
        done = {"scans": 0, "plans": 0}
        self.reload_targets()
        try:
            recovered = self._executor.recover()  # 上次行程中斷而卡在 executing 的 Plan（D26）
        except Exception:  # noqa: BLE001 — 復原失敗不能讓掃描與其他 Plan 停擺，下次 tick 再試
            log.exception("中斷復原失敗")
            recovered = []
        for report, target in recovered:
            log.warning("中斷復原：%s", visible(report), extra={"target": target})  # 含磁碟上的檔名，可能有換行等控制字元
            if target is not None:
                self.enqueue_scan(target, trigger="executor")
        with self._sf() as s:
            for run_id in lease.release_interrupted_scans(s):
                log.warning("run %s 的行程已中斷，標為 failed", run_id, extra={"run_id": run_id})
        if self.background:
            self._catch_up(now or utcnow())
        self.apply_full_policy(now)
        with self._sf() as s:
            queued = s.execute(
                select(ScanRun.id, ScanRun.trigger, ScanTarget.name).join(ScanTarget)
                .where(ScanRun.status == "queued").order_by(ScanRun.id)
            ).all()
        for run_id, trigger, name in queued:
            self.reload_targets()  # 前面的掃描可能跑很久；這段期間停用的 target 不再掃描
            with self._sf() as s:
                enabled = s.scalar(select(ScanTarget.enabled).where(ScanTarget.name == name))
            if not enabled or name not in {t.name for t in self._settings.targets}:
                self._fail_run(run_id, "target 已停用或不在設定中")
                continue
            t0 = time.perf_counter()
            try:
                self._scanner.run(name, trigger=trigger, queued_run_id=run_id, now=now, tz=self.tz,
                                  should_yield=lambda name=name: self._others_waiting(name))
            except Exception:  # noqa: BLE001 — 單一 target 出錯不能讓 worker 停擺
                log.exception("掃描 %s（run %s）失敗", name, run_id, extra={"target": name, "run_id": run_id})
            SCAN_DURATION.labels(name).observe(time.perf_counter() - t0)
            done["scans"] += 1

        with self._sf() as s:
            approved = list(s.scalars(select(Plan.id).where(Plan.status == "approved").order_by(Plan.id)))
        for plan_id in approved:
            self.reload_targets()  # 前面的掃描或 Plan 可能跑很久；這段期間調低的權限要立刻生效
            try:
                status = self._executor.execute(plan_id)
            except ExecutorError as exc:
                # 例如 target 正在掃描，下次 tick 再試
                log.info("plan %s 暫不執行：%s", plan_id, visible(str(exc)), extra={"plan_id": plan_id})
                continue
            except Exception:  # noqa: BLE001 — 單一 Plan 出錯不能讓其他 Plan 停擺；留在 executing 的由 recover() 處理
                log.exception("執行 plan %s 失敗", plan_id, extra={"plan_id": plan_id})
                continue
            if status == "pending_approval":  # 沒有人核准過，而現在需要核准：沒有動任何檔案
                log.info("plan %s 需要使用者核准，沒有執行", plan_id, extra={"plan_id": plan_id})
                continue
            PLAN_EXECUTIONS.labels(status).inc()
            done["plans"] += 1

        if self.background:
            done["content"], more = self._content.run(now, interrupted=self._wake.is_set)
            if more:
                self._wake.set()  # 還有待讀的：先看有沒有新工作，再接著讀

        now = now or utcnow()
        if self._pruned_at is None or now - self._pruned_at >= HISTORY_PRUNE_INTERVAL:
            done["history_pruned"] = self.prune_history(now)
            done["audit_pruned"] = self.prune_audit(now)
        return done

    def _others_waiting(self, scanning: str) -> bool:
        """有沒有別的 target 的掃描或已核准的 Plan 在等目前的掃描結束。"""
        with self._sf() as s:
            return s.scalar(select(ScanRun.id).join(ScanTarget).where(
                ScanRun.status == "queued", ScanTarget.name != scanning).limit(1)) is not None or s.scalar(
                select(Plan.id).where(Plan.status == "approved").limit(1)) is not None

    def _catch_up(self, now: datetime) -> None:
        """錯過預定的掃描就補一次，只列清單。排程存在記憶體裡，電腦關機或睡眠時錯過的那次不會自己執行。
        錯過之後已經嘗試過（不論成敗）就等下一次排程，不反覆重試。"""
        if self._ticked_at is None or now - self._ticked_at > WOKE_AFTER:
            self._settled_at = now + SETTLE
        self._ticked_at = now
        if now < self._settled_at:
            return
        for cfg in self._settings.targets:
            if not cfg.enabled:
                continue
            with self._sf() as s:
                t = s.scalar(select(ScanTarget).where(ScanTarget.name == cfg.name, ScanTarget.enabled.is_(True)))
                if t is None or baseline(s, t.id) is None:  # 從沒掃完過的不自動開始，第一次由使用者決定時間
                    continue
                last = max(d if d.tzinfo else d.replace(tzinfo=UTC) for d in s.execute(select(
                    func.max(ScanRun.queued_at), func.max(ScanRun.started_at), func.max(ScanRun.finished_at),
                ).where(ScanRun.target_id == t.id, ScanRun.scope.is_(None))).one() if d is not None)
                due = next_due(cfg.cron, last)
                if due is None or now < due + SETTLE:
                    continue
                run = enqueue(s, t.id, "catchup", mode="list").run
                log.info("%s：錯過 %s 的掃描，補掃一次（只列清單）", cfg.name, f"{due:%Y-%m-%d %H:%M}",
                         extra={"target": cfg.name, "run_id": run.id})

    def prune_audit(self, now: datetime | None = None) -> int:
        with self._sf() as s:
            try:
                n = prune_audit(s, self._settings.audit_days, now)
            except Exception:  # noqa: BLE001 — 清除失敗不影響排程，下次再試
                s.rollback()
                log.exception("清除 audit_log 失敗")
                return 0
        if n:
            log.info("清除 %d 筆超過 %d 天的 audit_log", n, self._settings.audit_days, extra={"pruned": n})
        return n

    def prune_history(self, now: datetime | None = None) -> int:
        """依各 target 的 history_days 清除過期的變更歷史，回傳總刪除筆數。只動索引。"""
        now = now or utcnow()
        total = 0
        with self._sf() as s:
            ids = dict(s.execute(select(ScanTarget.name, ScanTarget.id)).all())
            for cfg in self._settings.targets:
                if cfg.name not in ids or cfg.history_days == 0:
                    continue
                try:
                    n = prune_history(s, ids[cfg.name], cfg.history_days, now)
                except Exception:  # noqa: BLE001 — 單一 target 出錯不影響其他 target
                    s.rollback()
                    log.exception("清除 %s 的變更歷史失敗", cfg.name, extra={"target": cfg.name})
                    continue
                if n:
                    log.info("%s：清除 %d 筆超過 %d 天的變更歷史", cfg.name, n, cfg.history_days,
                             extra={"target": cfg.name, "pruned": n})
                    HISTORY_PRUNED.labels(cfg.name).inc(n)
                total += n
        self._pruned_at = now
        return total

    def _fail_run(self, run_id: int, note: str) -> None:
        with self._sf() as s:
            run = s.get(ScanRun, run_id)
            run.status, run.finished_at, run.notes = "failed", utcnow(), note
            s.commit()

    def _safe_tick(self) -> None:
        if self._lease_lost:
            log.error("worker 租約已被其他 worker 接手，本行程不再處理佇列；請確認只有一個 worker 後重新啟動")
            return
        try:
            self.tick()
        except Exception:  # noqa: BLE001
            log.exception("worker tick 失敗")

    def _safe_sync_config(self) -> None:
        try:
            self.sync_config()
        except Exception:  # noqa: BLE001 — 例如資料庫忙碌：下次再試，下次 tick 也會再同步
            log.exception("套用新的設定失敗")

    def _renew_lease(self) -> None:
        try:
            with self._sf() as s:
                ok = lease.renew(s, self._holder)
        except Exception:  # noqa: BLE001 — DB 暫時無法連線：下次再續約，過期前恢復就沒事
            log.exception("worker 租約續約失敗")
            return
        if not ok and not self._lease_lost:
            self._lease_lost = True
            log.error("worker 租約已被其他 worker 接手（本行程可能停頓超過 %s）", lease.LEASE_TTL)

    def start(self, poll_seconds: float = 10, cron: bool = True) -> BackgroundScheduler:
        """取得租約並啟動排程；已有其他 worker 在執行時引發 lease.LeaseHeld。
        持有者已錯過續約（多半是被強制結束、來不及釋放）時等租約過期再接手，不立刻結束，
        免得 Docker（restart: unless-stopped）、systemd（Restart=on-failure）一直重新啟動。
        cron=False（臨時模式，D37）：不排定時掃描，只處理 agent 觸發的掃描與已核准的 Plan。"""
        holder = lease.new_holder_id()
        with self._sf() as s:
            lease.acquire_waiting(s, holder, log=log)
        self._holder, self._lease_lost = holder, False
        sched = BackgroundScheduler()
        sched.add_job(self._renew_lease, "interval", seconds=lease.RENEW_SECONDS, id="lease",
                      coalesce=True, max_instances=1)
        if self._config is not None:
            sched.add_job(self._safe_sync_config, "interval", seconds=poll_seconds, id="config",
                          coalesce=True, max_instances=1)
        if cron:
            self._scheduler, self.background = sched, True
            self._schedule_crons()
        sched.start()
        self._stopping.clear()
        self._wake.set()  # 啟動後立即 tick 一次
        self._loop_thread = threading.Thread(target=self._loop, args=(poll_seconds,), name="fileatlas-tick", daemon=True)
        self._loop_thread.start()
        engine = self._sf.kw["bind"]
        if is_postgres(engine):
            self._listener = WorkListener(engine, self._wake.set)
            self._listener.start()
        return sched

    def _loop(self, poll_seconds: float) -> None:
        while not self._stopping.is_set():
            self._wake.wait(poll_seconds)
            self._wake.clear()  # tick 期間到來的通知會再設定一次，tick 結束後馬上再跑
            if self._stopping.is_set():
                return
            self._safe_tick()

    def stop(self, sched: BackgroundScheduler) -> None:
        """停止排程並釋放租約，讓下一個 worker 不必等租約過期。進行中的 tick 不會被等待。"""
        sched.shutdown(wait=False)
        self._stopping.set()
        self._wake.set()
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        if self._holder is not None:
            try:
                with self._sf() as s:
                    lease.release(s, self._holder)
            except Exception:  # noqa: BLE001 — 釋放失敗只是讓下一個 worker 多等 LEASE_TTL
                log.exception("釋放 worker 租約失敗")
            self._holder = None
