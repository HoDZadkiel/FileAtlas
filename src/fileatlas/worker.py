"""Worker：Scheduler + Surveyor + Executor。

- 依各 target 的 cron（增量）與 full_cron（全量）把掃描放進佇列（只寫 DB）
- 定期 tick：依序處理排隊中的掃描與已核准的 Plan
所有實際工作都在同一個 tick 內依序執行，同一時間只會有一個掃描或 Plan 在動檔案系統。
"""

from __future__ import annotations

import logging
import time

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings
from fileatlas.executor.runner import Executor, ExecutorError
from fileatlas.metrics import PLAN_EXECUTIONS, SCAN_DURATION
from fileatlas.store.models import Plan, ScanRun, ScanTarget, utcnow
from fileatlas.surveyor.runner import ScanRunner

log = logging.getLogger("fileatlas.worker")


class Worker:
    def __init__(self, sf: sessionmaker[Session], settings: Settings) -> None:
        self._sf = sf
        self._settings = settings
        self._scanner = ScanRunner(sf, settings)
        self._executor = Executor(sf, settings)

    def enqueue_scan(self, target_name: str, trigger: str = "cron", full: bool = False) -> int | None:
        """把掃描放進佇列；已有排隊或執行中的就不重複放。
        全量涵蓋增量：要求全量時，排隊中的增量直接升級；只有執行中的增量時，另排一筆全量。"""
        with self._sf() as s:
            t = s.scalar(select(ScanTarget).where(ScanTarget.name == target_name, ScanTarget.enabled.is_(True)))
            if t is None:
                return None
            pending = s.scalars(select(ScanRun).where(ScanRun.target_id == t.id,
                                                      ScanRun.status.in_(["queued", "running"]))).all()
            queued = next((r for r in pending if r.status == "queued"), None)
            if queued is not None:
                if full and queued.mode != "full":
                    queued.mode = "full"
                    s.commit()
                return queued.id
            if pending and (not full or pending[0].mode == "full"):
                return pending[0].id
            run = ScanRun(target_id=t.id, trigger=trigger, mode="full" if full else "incremental",
                          status="queued", queued_at=utcnow())
            s.add(run)
            s.commit()
            return run.id

    def tick(self) -> dict:
        """處理所有排隊中的掃描，再處理所有已核准的 Plan。回傳處理數量。"""
        done = {"scans": 0, "plans": 0}
        with self._sf() as s:
            queued = s.execute(
                select(ScanRun.id, ScanRun.trigger, ScanTarget.name, ScanTarget.enabled).join(ScanTarget)
                .where(ScanRun.status == "queued").order_by(ScanRun.id)
            ).all()
        names = {t.name for t in self._settings.targets}
        for run_id, trigger, name, enabled in queued:
            if not enabled or name not in names:
                self._fail_run(run_id, "target 已停用或不在設定中")
                continue
            t0 = time.perf_counter()
            try:
                self._scanner.run(name, trigger=trigger, queued_run_id=run_id)
            except Exception:  # noqa: BLE001 — 單一 target 出錯不能讓 worker 停擺
                log.exception("掃描 %s（run %s）失敗", name, run_id)
            SCAN_DURATION.labels(name).observe(time.perf_counter() - t0)
            done["scans"] += 1

        with self._sf() as s:
            approved = list(s.scalars(select(Plan.id).where(Plan.status == "approved").order_by(Plan.id)))
        for plan_id in approved:
            try:
                status = self._executor.execute(plan_id)
            except ExecutorError as exc:
                log.info("plan %s 暫不執行：%s", plan_id, exc)  # 例如 target 正在掃描，下次 tick 再試
                continue
            PLAN_EXECUTIONS.labels(status).inc()
            done["plans"] += 1
        return done

    def _fail_run(self, run_id: int, note: str) -> None:
        with self._sf() as s:
            run = s.get(ScanRun, run_id)
            run.status, run.finished_at, run.notes = "failed", utcnow(), note
            s.commit()

    def _safe_tick(self) -> None:
        try:
            self.tick()
        except Exception:  # noqa: BLE001
            log.exception("worker tick 失敗")

    def start(self, poll_seconds: float = 10) -> BackgroundScheduler:
        sched = BackgroundScheduler()
        for t in self._settings.targets:
            if t.enabled:
                sched.add_job(self.enqueue_scan, CronTrigger.from_crontab(t.cron), args=[t.name],
                              id=f"cron:{t.name}", coalesce=True, max_instances=1)
                if t.full_cron:
                    sched.add_job(self.enqueue_scan, CronTrigger.from_crontab(t.full_cron), args=[t.name],
                                  kwargs={"full": True}, id=f"cron-full:{t.name}", coalesce=True, max_instances=1)
        sched.add_job(self._safe_tick, "interval", seconds=poll_seconds, id="tick",
                      coalesce=True, max_instances=1, next_run_time=utcnow())
        sched.start()
        return sched
