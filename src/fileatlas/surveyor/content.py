"""補讀檔案內容（D63）：只列清單的掃描把新增與變更的檔案標成待讀（entries.extract_sig = "pending"），由這裡分批讀取。

由 worker 的 tick 呼叫，每次只做一小段時間就讓出，排隊中的掃描與已核准的 Plan 不必等全部讀完；待讀狀態在資料庫裡，
關機後從剩下的繼續。電腦閒置時全速讀；無法判斷有沒有人在用時限速讀；確定有人在用時不讀，除非待讀超過 MAX_WAIT，
否則一直沒有閒置的電腦會永遠缺內容。

讀檔期間不占用寫入鎖，寫入前重新確認那一筆的路徑、大小與時間都沒變：同一時間可能有人用 CLI 掃描或執行 Plan。
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings, TargetConfig
from fileatlas.extractors.pipeline import Job, JobResult
from fileatlas.platform.activity import Activity
from fileatlas.platform.fs import is_placeholder, keep_folders, to_os_path
from fileatlas.store.models import CONTENT_PENDING, Entry, Plan, ScanRun, ScanTarget, pending_content, utcnow
from fileatlas.store.targets import ROOT_MOVED, root_moved
from fileatlas.surveyor.current_rules import PathRules
from fileatlas.surveyor.queue import lock_target
from fileatlas.surveyor.runner import ScanAborted, _Scan, background_throttle
from fileatlas.surveyor.tags import recompute_rule_tags

log = logging.getLogger("fileatlas.content")

BUDGET_SECONDS = 20  # 一次 tick 最多讀多久；正在讀的那一批會先讀完
BATCH_BYTES = 64 * 1024 * 1024  # 一批的檔案大小合計，限速時一批才不會太久
MAX_WAIT = timedelta(hours=24)  # 待讀超過這麼久，有人在用也限速讀
RETRY_AFTER = 600  # 磁碟讀不到時，隔幾秒再試


class _Pass(_Scan):
    """沿用掃描寫入擷取結果的程式。不是一次掃描：錯誤記在最近一次的 run 底下，不更新它的計數、狀態與心跳。"""

    def _commit(self) -> None:
        self.s.commit()

    def read_batch(self, pool: ThreadPoolExecutor) -> int:
        """讀一批，回傳處理了幾個檔案。"""
        rows = self.s.execute(
            select(Entry.id, Entry.rel_path, Entry.name, Entry.ext, Entry.size, Entry.mtime_ns)
            .where(pending_content(self.target.id))
            .order_by(Entry.last_changed_run_id, Entry.id).limit(self.settings.extract_batch)).all()
        batch, total = [], 0
        for r in rows:
            batch.append(r)
            total += r.size
            if total >= BATCH_BYTES:
                break
        if not batch:
            return 0
        rules = PathRules(self.rules)  # 列清單之後規則可能改過：已經排除或列為敏感檔的不能讀
        jobs = self._jobs([r for r in batch if not any(rules.check(r.rel_path, "file"))])
        self.s.commit()  # 結束讀取交易，讀檔時不占著資料庫
        results = [r for r in pool.map(self._read_local, jobs) if r is not None]
        self._write({r.id: (r.rel_path, r.size, r.mtime_ns) for r in batch}, results)
        return len(batch)

    def _read_local(self, job: Job) -> JobResult | None:
        """列清單之後才變成只在雲端的檔案不讀（會觸發下載），回傳 None。"""
        try:
            st = os.stat(to_os_path(job.os_path), follow_symlinks=self.cfg.follow_symlinks)
        except OSError:
            pass  # 由開檔時記錄原因
        else:
            if is_placeholder(st):
                return None
        return self._extract(job)

    def _write(self, seen: dict[int, tuple[str, int, int]], results: list[JobResult]) -> None:
        lock_target(self.s, self.target.id)  # SQLite 因此先取得寫入鎖，以下的檢查與寫入之間不會有別人改動
        now = {e.id: e for e in self.s.scalars(select(Entry).where(Entry.id.in_(seen)).order_by(Entry.id)
                                               .with_for_update().execution_options(populate_existing=True))}
        fresh = [r for r in results if (e := now.get(r.entry_id)) is not None and e.target_id == self.target.id
                 and e.extract_sig == CONTENT_PENDING and (e.rel_path, e.size, e.mtime_ns) == seen[e.id]]
        kept = {r.entry_id for r in results}
        for e in now.values():
            if e.id not in kept and e.extract_sig == CONTENT_PENDING:
                e.extract_sig = None  # 不該讀的：留給下一次掃描依當時的規則處理，不再一直排在待讀裡
        for r in [r for r in fresh if r.unstable]:
            # 列清單之後又改過：讀到的內容和索引記的大小、時間對不上，不能留；下次掃描更新這一筆時再讀
            e = now[r.entry_id]
            e.extract_sig, e.needs_recheck = None, True
        self._save_results([r for r in fresh if not r.unstable])
        self.s.commit()


class ContentReader:
    def __init__(self, sf: sessionmaker[Session], settings: Settings, activity: Activity,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._sf, self._settings, self._activity, self._clock = sf, settings, activity, clock
        self._retry_at: dict[str, float] = {}

    def run(self, now: datetime | None = None, budget: float = BUDGET_SECONDS,
            interrupted: Callable[[], bool] = lambda: False) -> tuple[int, bool]:
        """讀到時間用完為止，回傳 (讀了幾個檔案, 是否還有可以馬上接著讀的)。interrupted：有新工作要先處理。"""
        now, end = now or utcnow(), self._clock() + budget
        done = 0
        for cfg in self._settings.targets:
            if not cfg.enabled or self._clock() < self._retry_at.get(cfg.name, 0):
                continue
            with self._sf() as s:
                target = s.scalar(select(ScanTarget).where(ScanTarget.name == cfg.name, ScanTarget.enabled.is_(True)))
                if target is None or not self._may_read(s, target, now):
                    continue
                try:
                    n, more = self._read(s, cfg, target, end, interrupted)
                except ScanAborted as exc:  # 磁碟或網路位置沒有連線：檔案留在待讀
                    s.rollback()
                    log.warning("%s：暫停讀取檔案內容：%s", cfg.name, exc, extra={"target": cfg.name})
                    self._retry_at[cfg.name] = self._clock() + RETRY_AFTER
                    continue
                done += n
                if more:
                    return done, True
        return done, False

    def _may_read(self, s: Session, target: ScanTarget, now: datetime) -> bool:
        oldest = s.scalar(select(Entry.last_changed_run_id).where(pending_content(target.id))
                          .order_by(Entry.last_changed_run_id).limit(1))
        if oldest is None or self._busy(s, target.id):
            return False
        if self._activity.idle() is not False:
            return True
        since = s.scalar(select(ScanRun.started_at).where(ScanRun.id == oldest))
        return since is None or now - (since if since.tzinfo else since.replace(tzinfo=UTC)) >= MAX_WAIT

    @staticmethod
    def _busy(s: Session, target_id: int) -> bool:
        """正在掃描，或 Executor 正在改動檔案。"""
        return (s.scalar(select(ScanRun.id).where(ScanRun.target_id == target_id, ScanRun.status == "running").limit(1))
                or s.scalar(select(Plan.id).where(Plan.target_id == target_id, Plan.status == "executing").limit(1))
                ) is not None

    def _read(self, s: Session, cfg: TargetConfig, target: ScanTarget, end: float,
              interrupted: Callable[[], bool]) -> tuple[int, bool]:
        run = s.scalar(select(ScanRun).where(ScanRun.target_id == target.id, ScanRun.started_at.is_not(None))
                       .order_by(ScanRun.id.desc()).limit(1))
        if run is None:
            return 0, False
        work = _Pass(s, self._settings, cfg, target, run, throttle=background_throttle(cfg, self._activity))
        work._check_mount(str(cfg.root))
        if run.fs_network and work.run.fs_network is False:
            raise ScanAborted("上次掃描時是網路檔案系統，現在是本機，疑似共享沒有掛上")
        if root_moved(target):
            raise ScanAborted(ROOT_MOVED)
        done = 0
        workers = ThreadPoolExecutor(max_workers=self._settings.extract_workers, thread_name_prefix="content")
        with keep_folders(), workers as pool:
            while True:
                n = work.read_batch(pool)
                done += n
                if n == 0:
                    if done:
                        recompute_rule_tags(s, target.id, cfg, work.rules)  # 類型由內容判斷，標籤要跟著更新
                        s.commit()
                        log.info("%s：補讀完成", cfg.name, extra={"target": cfg.name})
                    return done, False
                if self._clock() >= end or interrupted():
                    return done, True
