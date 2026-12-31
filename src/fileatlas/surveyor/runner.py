"""一次 scan run 的編排：
鎖 → 根目錄檢查 → 逐目錄比對寫入（新增 / 修改的檔案送執行緒池擷取特徵）
→ 移動配對 → 安全閥 → 套用刪除 → 重算彙總。

各種模式都會走完整棵目錄樹比對 metadata，差別在讀不讀內容：
- list：只列清單，新增與變更的檔案標成待讀，由 surveyor/content.py 之後補讀（D63）
- incremental：只重讀新增、大小或 mtime 有變、或擷取設定改過的檔案
- full：重讀所有檔案內容；hash 改變但大小與 mtime 沒變的檔案記為 modified（內容被保留 mtime 的工具改過、或位元損壞）
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, tzinfo
from itertools import islice
from pathlib import Path

from sqlalchemy import Row, bindparam, case, delete, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased, sessionmaker

from fileatlas.config import Settings, TargetConfig
from fileatlas.extractors.base import ENTRY_FIELDS, ExtractOptions, FileMeta
from fileatlas.extractors.pipeline import Job, JobResult, run_job
from fileatlas.extractors.plugins.mime import guess_by_extension
from fileatlas.extractors.registry import active_extractors, load_extractors, signature
from fileatlas.extractors.reader import BackgroundThrottle, Throttle
from fileatlas.platform.activity import Activity
from fileatlas.platform.fs import (
    FsEntry,
    ListTimeout,
    clamp_ns,
    classify_os_error,
    disk_total_bytes,
    filesystem_type,
    is_network_path,
    list_dir,
    list_dir_timeout,
    probe_case_sensitive,
    to_os_path,
)
from fileatlas.platform.names import NormalizedName, normalize_name, restore_name, split_ext, storable
from fileatlas.store.history import PRUNE_BATCH
from fileatlas.store.models import (
    CONTENT_PENDING,
    Entry,
    EntryHistory,
    EntryTag,
    EntryText,
    Feature,
    Plan,
    ScanError,
    ScanPendingDeletion,
    ScanRun,
    ScanTarget,
    utcnow,
)
from fileatlas.store.targets import resolve_case
from fileatlas.surveyor import lease
from fileatlas.surveyor.moves import Match, Rec, match_moves
from fileatlas.surveyor.queue import BACKGROUND_TRIGGERS, apply_full_policy, lock_target
from fileatlas.surveyor.reconcile import Known, Observed, diff_dir
from fileatlas.surveyor.rules import Rules
from fileatlas.surveyor.safety import drop_unknown, is_suspicious
from fileatlas.surveyor.tags import recompute_rule_tags

log = logging.getLogger("fileatlas.surveyor")

HEARTBEAT_SECONDS = lease.RENEW_SECONDS
DELETE_CHUNK = 500
MAX_LOCK_SECONDS = 5  # 走訪目錄期間，最久多久 commit 一次
# 每一筆索引、每一筆歷史都存完整的相對路徑，不設上限的話，很小的一棵深層資料夾就能寫滿資料庫的磁碟。
# 一般的檔案遠低於這兩個值（Linux 單一路徑的上限是 4096 位元組）；超過的記為 too_long 錯誤，不靜默略過
MAX_PATH_BYTES = 8192  # 相對路徑的 UTF-8 長度
DEFAULT_MAX_DEPTH = 256  # target 沒有設定 max_depth 時最多展開幾層
MAX_BIGINT = 2**63 - 1  # 資料庫整數欄位的上限；稀疏檔的宣告大小加起來可以超過
MAX_NOTE = 2000  # run 備註保留的字數
# 修改時間比現在晚這麼多，就不是「正在寫入」，而是刻意設定或時鐘錯誤的固定值
FUTURE_MTIME_NS = 3600 * 1_000_000_000
# 每次掃描都會再記一次同樣的錯誤：只保留最近幾次有錯誤的 run，每次 run 也有上限（errors 仍是實際總數）
KEEP_ERROR_RUNS = 10
MAX_RUN_ERRORS = 10_000
# 只列清單的掃描為了認出搬移最多讀多少內容；超過的檔案當成刪除與新增
MOVE_READ_BYTES = 512 * 1024 * 1024


class ScanAborted(Exception):
    """根目錄異常等情況，整個 run 標為 failed，且不做任何刪除。"""


class _LockLost(Exception):
    """這次掃描已被判定中斷並放行給別人（例如電腦睡眠後醒來）：不能再寫入。"""


@dataclass(slots=True)
class _Dir:
    id: int
    rel_path: str
    os_path: str
    depth: int


@dataclass(slots=True)
class _RunState:
    """掃描進行中的 run 計數與結果。不放在 ORM 物件上：那樣每次 autoflush 都會更新 scan_runs 這一列，
    PostgreSQL 會從第一次更新一路鎖到 commit（一批 batch_dirs 個資料夾），心跳執行緒與 worker 的
    中斷檢查都只能等。改成只在 commit 前的 _hold_lock 一次寫入。"""

    id: int
    mode: str
    scanned: int = 0
    added: int = 0
    modified: int = 0
    meta_changed: int = 0
    deleted: int = 0
    moved: int = 0
    errors: int = 0
    vanished: int = 0
    pending_deletions: int = 0
    status: str = "running"
    notes: str | None = None
    finished_at: datetime | None = None
    fs_type: str | None = None
    fs_network: bool | None = None

    @classmethod
    def of(cls, run: ScanRun) -> _RunState:
        """從 run 目前的值開始（排隊時寫下的備註等要保留）。"""
        st = cls(run.id, run.mode)
        for f in st.__slots__:
            if f in ("id", "mode", "status"):
                continue
            value = getattr(run, f)
            setattr(st, f, 0 if value is None and f not in _NULLABLE else value)
        return st

    def values(self) -> dict:
        return {f: getattr(self, f) for f in self.__slots__ if f not in ("id", "mode")}


_NULLABLE = frozenset({"notes", "finished_at", "fs_type", "fs_network"})


def _failure_note(exc: Exception) -> str:
    """寫進 run 備註的失敗原因。備註會經由 API 回傳；資料庫錯誤的訊息可能含 SQL 參數（擷取的內文、檔名），
    只留錯誤代號，完整內容在日誌。"""
    if isinstance(exc, SQLAlchemyError):
        orig = getattr(exc, "orig", None) or exc
        return f"資料庫錯誤（{getattr(orig, 'sqlite_errorname', None) or type(orig).__name__}），詳細內容請看日誌"
    return storable(f"{type(exc).__name__}: {exc}", MAX_NOTE)


def _feature(res: JobResult, extractor: str, key: str) -> object:
    f = next((f for f in res.features if f.extractor == extractor), None)
    return (f.data or {}).get(key) if f is not None else None


def _known(e: Entry) -> Known:
    return Known(
        id=e.id,
        name=e.name,
        kind=e.kind,
        size=e.size,
        mtime_ns=e.mtime_ns,
        mode=e.mode,
        uid=e.uid,
        gid=e.gid,
        win_attrs=e.win_attrs,
        is_sensitive=e.is_sensitive,
        is_placeholder=e.is_placeholder,
        needs_recheck=e.needs_recheck,
        name_raw=e.name_raw,
    )


def _fs_values(fe: FsEntry) -> dict:
    return {
        "kind": fe.kind,
        "name": fe.name,
        "name_raw": fe.name_raw,
        "name_encoding_ok": fe.name_encoding_ok,
        "ext": split_ext(fe.name) if fe.kind == "file" else "",
        "size": fe.size,
        "mtime_ns": fe.mtime_ns,
        "ctime_ns": fe.ctime_ns,
        "birthtime_ns": fe.birthtime_ns,
        "inode": fe.inode,
        "device": fe.device,
        "uid": fe.uid,
        "gid": fe.gid,
        "owner": fe.owner,
        "mode": fe.mode,
        "win_attrs": fe.win_attrs,
        "is_placeholder": fe.is_placeholder,
    }


class ScanRunner:
    def __init__(self, sf: sessionmaker[Session], settings: Settings, activity: Activity | None = None) -> None:
        self._sf = sf
        self._settings = settings
        self._activity = activity or Activity()

    # ---- 公開入口 -------------------------------------------------------

    def run(self, target_name: str, trigger: str = "manual", queued_run_id: int | None = None,
            full: bool = False, now: datetime | None = None, tz: tzinfo | None = None,
            mode: str | None = None) -> int:
        """執行一次掃描，回傳 run id。mode 沒有給時依 full 決定是全量或增量。queued_run_id 指定時接手那筆排隊中的 run（模式依該筆 run；是全量時
        在開始的當下依 full_policy 再決定一次，now 與 tz 供判斷時段，可能因此延後或改做增量）。"""
        cfg = self._settings.target(target_name)
        with self._sf() as s:
            target = s.scalar(select(ScanTarget).where(ScanTarget.name == target_name))
            if target is None:
                raise KeyError(f"target {target_name} 尚未同步進 DB，請先執行 fileatlas targets sync")
            if not target.enabled:
                raise ValueError(f"target {target_name} 已停用")
            run = self._start_run(s, target, trigger, queued_run_id, full, now, tz, mode)
            if run.status != "running":  # skipped，或全量依策略延後
                return run.id
            stop = threading.Event()
            beat = threading.Thread(target=self._heartbeat, args=(run.id, stop), name="fileatlas-scan-beat", daemon=True)
            beat.start()
            try:
                # 使用者沒有在等的掃描：電腦有人在用時限速讀（D63）
                slow = run.mode != "full" and run.trigger in BACKGROUND_TRIGGERS
                _Scan(s, self._settings, cfg, target, run,
                      background_throttle(cfg, self._activity) if slow else None).execute()
            except _LockLost:
                s.rollback()
                log.error("run %s 已被判定中斷，停止掃描", run.id, extra={"target": target_name, "run_id": run.id})
            except BaseException as exc:  # 含 Ctrl+C：立即釋放 target
                s.rollback()
                if lease.beat_scan(s, run.id):
                    run = s.get(ScanRun, run.id)
                    run.status = "failed"
                    run.finished_at = utcnow()
                    run.notes = _failure_note(exc) if isinstance(exc, Exception) else "掃描被中斷"
                s.commit()
                if not isinstance(exc, ScanAborted):
                    raise
            finally:
                stop.set()
                beat.join()
            return run.id

    # ---- 內部 ---------------------------------------------------------

    def _heartbeat(self, run_id: int, stop: threading.Event) -> None:
        """掃描期間定期更新心跳。寫入鎖被掃描本身占用時會失敗，那段時間別人同樣無法放行這筆 run。"""
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with self._sf() as s:
                    lease.beat_scan(s, run_id)
                    s.commit()
            except Exception:  # noqa: BLE001 — 下次再試
                log.debug("run %s 的心跳更新失敗", run_id, exc_info=True)

    def _start_run(self, s: Session, target: ScanTarget, trigger: str, queued_run_id: int | None,
                   full: bool, policy_now: datetime | None, tz: tzinfo | None, mode: str | None = None) -> ScanRun:
        now = utcnow()
        lease.release_interrupted_scans(s, target.id)
        lock_target(s, target.id)  # 到 commit 之前，別人不能把這筆排隊中的增量升級成全量
        active = s.scalar(select(ScanRun.id).where(ScanRun.target_id == target.id, ScanRun.status == "running"))
        blocking = f"run {active} 進行中" if active is not None else None
        executing = s.scalar(select(Plan.id).where(Plan.target_id == target.id, Plan.status == "executing"))
        if executing is not None:
            blocking = f"plan {executing} 執行中"  # Executor 正在改動檔案，此時掃描會看到半套狀態
        if queued_run_id is not None:
            run = s.get(ScanRun, queued_run_id, populate_existing=True)
            if full:
                run.mode = "full"
            elif run.mode == "full" and blocking is None:
                # 排隊之後才升級的、或等前面的掃描等到超出時段的，都要在開始的當下重新判斷
                at = policy_now or now
                apply_full_policy(s, run, self._settings.target(target.name).full_policy, at, at.astimezone(tz))
                if run.status != "queued":
                    s.commit()
                    return run
            run.started_at = now
        else:
            run = ScanRun(target_id=target.id, trigger=trigger, mode=mode or ("full" if full else "incremental"),
                          queued_at=now, started_at=now)
            s.add(run)
        if blocking is not None:
            run.status = "skipped"
            run.finished_at = now
            run.notes = blocking
        else:
            run.status = "running"
            run.holder, run.heartbeat_at = lease.new_holder_id(), now
        s.commit()
        return run


def background_throttle(cfg: TargetConfig, activity: Activity) -> Throttle:
    return BackgroundThrottle(activity.idle, cfg.read_limit_mib_s * 1024 * 1024 if cfg.read_limit_mib_s else None)


class _Scan:
    """單次掃描的狀態與步驟。"""

    def __init__(self, s: Session, settings: Settings, cfg: TargetConfig, target: ScanTarget, run: ScanRun,
                 throttle: Throttle | None = None):
        self.s = s
        self.settings = settings
        self.cfg = cfg
        self.target = target
        self.run = _RunState.of(run)
        self.os_root = to_os_path(str(Path(cfg.root)))
        self.rules = Rules(cfg, target.case_sensitive)
        self.full = run.mode == "full"
        self.list_only = run.mode == "list"
        # 伺服器時鐘比本機慢時，剛寫入的檔案 mtime 看起來比實際舊：加上 clock_skew_seconds，
        # 避免把仍在寫入的檔案當成穩定（D35）
        window_s = settings.mtime_granularity_s + cfg.clock_skew_seconds
        self.racy_cutoff_ns = time.time_ns() - int(window_s * 1_000_000_000)
        self.network = False  # 掃描開始時偵測（_check_mount）
        self.net_streak = 0  # 連續的網路錯誤數；成功列舉目錄或開檔就歸零
        self.throttle = throttle or (Throttle(cfg.read_limit_mib_s * 1024 * 1024) if cfg.read_limit_mib_s else None)
        self.unknown: list[str] = []
        self.candidates: dict[str, int] = {}  # rel_path -> entry id（最上層的刪除候選）
        self.visited_dirs: set[tuple[str | None, str | None]] = set()
        self.linked: deque[tuple[_Dir, tuple[str | None, str | None]]] = deque()  # 經由連結的資料夾，最後才掃描
        self.added_ids: list[int] = []
        # 特徵擷取
        self.opts = ExtractOptions.from_target(cfg)
        self.extractors = active_extractors(load_extractors(), self.opts)
        self.sig = signature(self.extractors, self.opts)
        self.jobs: list[Job] = []
        self.unread: dict[int, bool] = {}  # 內容有變、還沒重讀的 entry id -> 原本的 needs_recheck
        self.pending_hist: dict[int, EntryHistory] = {}  # 等擷取完補上 new_hash 的歷史紀錄
        self.pool: ThreadPoolExecutor | None = None
        self.prematched: dict[int, int] = {}  # 搬移預配對：新 entry id -> 沿用擷取結果的來源 entry id
        self.merged: dict[int, int] = {}  # 移動配對：新 entry id -> 併入的舊 entry id
        self.max_depth = DEFAULT_MAX_DEPTH if cfg.max_depth is None else cfg.max_depth
        self.real_root = os.path.realpath(to_os_path(str(Path(cfg.root)))) if cfg.follow_symlinks else ""

    # ---- 主流程 -------------------------------------------------------

    def _detect_case(self, os_root: str) -> None:
        """設定與 profile 都沒指定大小寫時，以唯讀方式實測並記入 scan_targets（D34）。
        根目錄無法判斷就再試前幾個子資料夾；都無法判斷時維持原值。"""
        case, source = resolve_case(self.cfg, self.settings.effective_profile, self.target)
        if source not in ("detected", "platform"):
            return
        found, dirs = None, [os_root]
        try:
            with os.scandir(os_root) as it:
                dirs += [de.path for de in islice((d for d in it if d.is_dir(follow_symlinks=False)), 20)]
            for d in dirs:
                found = probe_case_sensitive(d)
                if found is not None:
                    break
        except OSError:
            return
        if found is not None and (found, "detected") != (case, source):
            self.target.case_sensitive, self.target.case_source = found, "detected"
            self.rules = Rules(self.cfg, found)

    def _check_mount(self, root: str) -> None:
        """掃描前確認掛載還在（D35）：記錄檔案系統類型；容量讀不到或為 0、或上次是網路檔案系統
        這次卻是本機（共享沒掛上，看到的是底下的空資料夾）就中止，不做任何刪除。"""
        try:
            total = disk_total_bytes(root)
        except OSError as exc:
            raise ScanAborted(f"根目錄無法存取，疑似掛載消失：{exc}") from exc
        if total <= 0:
            raise ScanAborted("根目錄所在磁碟容量為 0，疑似掛載消失；本次不做任何刪除")
        self.run.fs_type, self.run.fs_network = filesystem_type(root), is_network_path(root)
        self.network = self.run.fs_network is True
        prev = self.s.scalar(
            select(ScanRun).where(ScanRun.target_id == self.target.id, ScanRun.id != self.run.id,
                                  ScanRun.fs_network.is_not(None)).order_by(ScanRun.id.desc()).limit(1)
        )
        if prev is not None and prev.fs_network and self.run.fs_network is False:
            raise ScanAborted(
                f"掛載類型改變：上次是網路檔案系統（{prev.fs_type or '未知'}），這次是本機"
                f"（{self.run.fs_type or '未知'}），疑似共享沒有掛上；本次不做任何刪除"
            )

    def execute(self) -> None:
        self._check_mount(str(Path(self.cfg.root)))
        self._detect_case(self.os_root)
        self._prune_errors()
        root = self._root_entry()
        self._reattach_strays()  # 舊版留下的不一致會讓掃描每次都失敗，先修好
        total_before = self.s.scalar(
            select(func.count()).select_from(Entry).where(Entry.target_id == self.target.id, Entry.rel_path != "")
        )
        queue = deque([_Dir(root.id, "", self.os_root, 0)])
        dirs_done, last_commit = 0, time.monotonic()
        with ThreadPoolExecutor(max_workers=self.settings.extract_workers, thread_name_prefix="extract") as pool:
            self.pool = pool
            while queue or self.linked:
                d = queue.popleft() if queue else self._next_linked()
                if d is None:
                    continue
                queue.extend(self._process_dir(d))
                if len(self.jobs) >= self.settings.extract_batch:
                    self._flush_jobs()
                dirs_done += 1
                if dirs_done % self.settings.batch_dirs == 0 or time.monotonic() - last_commit > MAX_LOCK_SECONDS:
                    self._flush_jobs()
                    self._commit()
                    last_commit = time.monotonic()
            self._flush_jobs()
        self._finalize(total_before)

    def _hold_lock(self) -> None:
        """commit 前呼叫：確認 run 仍是自己的，並在同一個交易內寫入計數與心跳，到 commit 之前別人都無法放行。
        scan_runs 這一列只在這裡更新，所以掃描交易只在這裡到 commit 之間鎖住它；其他時間心跳執行緒
        每 30 秒照常更新心跳、worker 的中斷檢查也不必等整批掃完（PostgreSQL 的列鎖）。"""
        self.s.flush()  # 先送出這一批的索引變更，鎖住 scan_runs 的時間只剩 commit 本身
        if not lease.beat_scan(self.s, self.run.id, **self.run.values()):
            raise _LockLost

    def _commit(self) -> None:
        self._hold_lock()
        self.s.commit()

    def _prune_errors(self) -> None:
        """清掉這個 target 較舊的掃描錯誤（最近幾次有錯誤的 run 保留）。分批 commit，不長時間占住寫入鎖。"""
        runs = select(ScanRun.id).where(ScanRun.target_id == self.target.id, ScanRun.id != self.run.id)
        oldest = self.s.scalar(runs.where(ScanRun.errors > 0).order_by(ScanRun.id.desc())
                               .offset(KEEP_ERROR_RUNS - 1).limit(1))
        if oldest is None:
            return
        old = select(ScanError.id).where(ScanError.run_id.in_(runs.where(ScanRun.id < oldest))).limit(PRUNE_BATCH)
        while ids := list(self.s.scalars(old)):
            for i in range(0, len(ids), DELETE_CHUNK):
                self.s.execute(delete(ScanError).where(ScanError.id.in_(ids[i : i + DELETE_CHUNK])))
            self._commit()

    def _root_entry(self) -> Entry:
        root = self.s.scalar(select(Entry).where(Entry.target_id == self.target.id, Entry.rel_path == ""))
        if root is None:
            root = Entry(
                target_id=self.target.id, parent_id=None, kind="dir", rel_path="", name="",
                depth=0, mtime_ns=0, first_seen_run_id=self.run.id, last_changed_run_id=self.run.id,
            )
            self.s.add(root)
            self.s.flush()
        return root

    def _process_dir(self, d: _Dir) -> list[_Dir]:
        try:
            if self.network:
                fs_list, errs = list_dir_timeout(d.os_path, self.cfg.list_timeout_seconds,
                                                 self.cfg.follow_symlinks, self.cfg.inode_stable, self.os_root)
            else:
                fs_list, errs = list_dir(d.os_path, self.cfg.follow_symlinks, self.cfg.inode_stable, None, self.os_root)
        except ListTimeout as exc:
            # 卡住的列舉收不回來，繼續往下掃只會越卡越多（D35）
            raise ScanAborted(f"{exc}；本次不做任何刪除") from exc
        except OSError as exc:
            if d.rel_path == "":
                raise ScanAborted(f"根目錄無法列舉：{exc}") from exc
            self.unknown.append(d.rel_path)
            self._error(d.rel_path, classify_os_error(exc), str(exc))
            return []
        self.net_streak = 0
        if d.rel_path == "":
            if not fs_list and not errs:
                raise ScanAborted("資料夾是空的，沒有檔案可以掃描；如果裡面應該有檔案，請確認磁碟或網路位置已連線。本次不做任何刪除")
            st = os.stat(d.os_path)
            self.s.get(Entry, d.id).mtime_ns = clamp_ns(st.st_mtime_ns)
            self.visited_dirs.add((str(st.st_dev), str(st.st_ino)))  # 指向根目錄的連結不再掃一次

        failed: list[NormalizedName] = []  # 還在、但讀不到的項目
        for e in errs:
            n = normalize_name(e.os_name)
            rel = self._child_rel(d.rel_path, n.name)
            if e.error_type == "vanished":
                self.run.vanished += 1
            else:
                self._error(rel, e.error_type, e.message)
                # 看不到的項目不能當成被刪除
                self.unknown.append(rel)
                failed.append(n)

        observed, too_long = [], 0
        real_dir = os.path.realpath(d.os_path) if self.cfg.follow_symlinks else None
        for fe in fs_list:
            rel = self._child_rel(d.rel_path, fe.name)
            verdict = self.rules.evaluate(rel, fe.kind)
            if verdict.excluded:
                continue
            if len(rel.encode()) > MAX_PATH_BYTES:
                too_long += 1
                self.unknown.append(rel)  # 沒有索引不等於被刪除：先前版本索引過的要保留
                continue
            sensitive = verdict.sensitive or (
                real_dir is not None and fe.kind == "file" and self._links_to_sensitive(real_dir, fe.os_name))
            observed.append(Observed(fe, rel, sensitive))
        if too_long:
            self._error(d.rel_path, "too_long", f"{too_long} 個項目的路徑超過 {MAX_PATH_BYTES} 位元組，沒有索引")
        rows = {
            e.name: e
            for e in self.s.scalars(select(Entry).where(Entry.target_id == self.target.id, Entry.parent_id == d.id))
        }
        # 索引中的項目這次讀不到時，不能讓另一個正規化後同名的項目頂替它
        held = {n.name for n in failed if n.name in rows and rows[n.name].name_raw == n.raw}
        twins = [o for o in observed if o.fs.name in held]
        if twins:
            observed = [o for o in observed if o.fs.name not in held]
        diff = diff_dir(observed, {n: _known(e) for n, e in rows.items()})
        self.run.scanned += len(observed)

        current: dict[str, tuple[Entry, Observed]] = {}
        for o in diff.collisions + twins:
            self._error(o.rel_path, "encoding", f"名稱正規化後與同目錄其他項目相同：{o.fs.os_name!r}")
        if diff.replaced:
            self._delete_subtrees([rows[k.name].rel_path for k, _ in diff.replaced])
        new_entries = [(self._add(d, o), o) for o in diff.added + [o for _, o in diff.replaced]]
        self.s.flush()  # 同一目錄的新增項目一次 flush 取得 id
        for e, o in new_entries:
            self._record_added(e)
            current[o.fs.name] = (e, o)
        for k, o in diff.modified:
            self._update(rows[k.name], o, "modified")
        for k, o in diff.meta_changed:
            self._update(rows[k.name], o, "meta_changed")
        for k, o in diff.touched:
            rows[k.name].mtime_ns = o.fs.mtime_ns
        for k, o in diff.modified + diff.meta_changed + diff.touched + diff.unchanged:
            row = rows[k.name]
            if row.name_raw != o.fs.name_raw:  # 磁碟上改成另一種寫法（例如 NFD 改成 NFC）：Executor 靠它組出真正的路徑
                row.name_raw, row.name_encoding_ok = o.fs.name_raw, o.fs.name_encoding_ok
            current[o.fs.name] = (row, o)
        for k in diff.missing:
            self.candidates[rows[k.name].rel_path] = k.id
        self.s.flush()

        added = {o.fs.name for o in diff.added} | {o.fs.name for _, o in diff.replaced}
        changed = added | {o.fs.name for _, o in diff.modified}
        reused = set() if self.full else self._prematch_moves([current[n][0] for n in added if n in current])
        for name, (entry, o) in current.items():
            if entry.kind == "file":
                if entry.id in reused:
                    continue
                self._plan_extraction(entry, os.path.join(d.os_path, o.fs.os_name),
                                      force=self.full or name in changed, changed=name in changed)

        children: list[_Dir] = []
        for entry, o in current.values():
            if entry.kind != "dir":
                continue
            child = _Dir(entry.id, o.rel_path, os.path.join(d.os_path, o.fs.os_name), d.depth + 1)
            if child.depth >= self.max_depth:
                if self.cfg.max_depth is None:  # 內建的上限不是使用者要求的範圍：說明原因，已有的紀錄也不刪
                    self._error(o.rel_path, "too_long",
                                f"資料夾超過 {self.max_depth} 層，底下沒有掃描；需要更深時請設定 max_depth")
                    continue
                # 不展開的資料夾，其底下既有的紀錄已超出範圍，列為刪除候選
                self._drop_below(entry.id)
                continue
            if self.cfg.follow_symlinks:
                key = (o.fs.device, o.fs.inode)
                if os.path.islink(child.os_path) or os.path.isjunction(child.os_path):
                    self.linked.append((child, key))
                    continue
                if o.fs.inode and key in self.visited_dirs:
                    self._error(o.rel_path, "io", "偵測到目錄迴圈，略過")
                    continue
                self.visited_dirs.add(key)
            children.append(child)
        return children

    def _next_linked(self) -> _Dir | None:
        """取出下一個經由連結的資料夾；同一個資料夾已經掃過就略過。等真正的資料夾都掃完才處理，
        否則先遇到連結時，真正的路徑底下會沒有索引。"""
        d, key = self.linked.popleft()
        if key[1] and key in self.visited_dirs:
            self._error(d.rel_path, "io", "連結指向的資料夾已經掃描過，略過")
            self._drop_below(d.id)
            return None
        self.visited_dirs.add(key)
        return d

    def _drop_below(self, entry_id: int) -> None:
        """不展開的資料夾：把底下既有的紀錄列為刪除候選（仍會先經過搬移配對）。"""
        for sub in self.s.scalars(select(Entry).where(Entry.parent_id == entry_id)):
            self.candidates[sub.rel_path] = sub.id

    # ---- 寫入 ---------------------------------------------------------

    @staticmethod
    def _child_rel(parent_rel: str, name: str) -> str:
        return f"{parent_rel}/{name}" if parent_rel else name

    def _links_to_sensitive(self, real_dir: str, os_name: str) -> bool:
        """跟隨連結時，路徑上的名稱可能和真正的檔案不同（檔案連結，或位於連結的資料夾底下）：
        也用真正的位置比對敏感檔規則。在根目錄底下時以相對路徑比對，和一般項目相同。"""
        real = os.path.join(real_dir, os_name)
        if os.path.islink(real):
            real = os.path.realpath(real)
        prefix = self.real_root.rstrip(os.sep) + os.sep
        rel = real[len(prefix):] if real.startswith(prefix) else os.path.splitdrive(real)[1]
        return self.rules.is_sensitive(normalize_name(rel.replace(os.sep, "/").lstrip("/")).name)

    def _racy(self, fe: FsEntry) -> bool:
        """可能正在寫入。遠在未來的時間不算，否則這種檔案每次掃描都要完整重讀一次。"""
        latest = time.time_ns() + FUTURE_MTIME_NS + int(self.cfg.clock_skew_seconds * 1_000_000_000)
        return fe.kind == "file" and self.racy_cutoff_ns <= fe.mtime_ns <= latest

    def _add(self, d: _Dir, o: Observed) -> Entry:
        e = Entry(
            target_id=self.target.id,
            parent_id=d.id,
            rel_path=o.rel_path,
            depth=d.depth + 1,
            is_sensitive=o.sensitive,
            needs_recheck=self._racy(o.fs),
            first_seen_run_id=self.run.id,
            last_changed_run_id=self.run.id,
            **_fs_values(o.fs),
        )
        if e.kind == "file":
            e.mime = guess_by_extension(e.name)  # 先以副檔名推定；可讀內容的檔案稍後由 mime extractor 覆寫
        self.s.add(e)
        return e

    def _record_added(self, e: Entry) -> None:
        h = self._history(e.id, "added", e.kind, new_path=e.rel_path, new_size=e.size, new_mtime=e.mtime_ns)
        self.pending_hist[e.id] = h
        self.added_ids.append(e.id)
        self.run.added += 1

    def _update(self, e: Entry, o: Observed, change: str) -> None:
        old_size, old_mtime, old_hash = e.size, e.mtime_ns, e.hash_xx
        for k, v in _fs_values(o.fs).items():
            setattr(e, k, v)
        e.is_sensitive = o.sensitive
        e.needs_recheck = self._racy(o.fs)
        if change == "modified" and old_size == e.size and old_mtime == e.mtime_ns:
            # 只是上一輪的 needs_recheck 複查，實際沒變（M2 起會以 hash 再確認）
            return
        e.last_changed_run_id = self.run.id
        h = self._history(
            e.id, change, e.kind, old_path=e.rel_path, new_path=e.rel_path,
            old_size=old_size, new_size=e.size, old_mtime=old_mtime, new_mtime=e.mtime_ns,
            old_hash=old_hash, new_hash=old_hash if change == "meta_changed" else None,
        )
        if change == "modified":
            self.pending_hist[e.id] = h
            self.run.modified += 1
        else:
            self.run.meta_changed += 1

    def _history(self, entry_id: int, change: str, kind: str, *, old_path=None, new_path=None,
                 old_size=None, new_size=None, old_mtime=None, new_mtime=None,
                 old_hash=None, new_hash=None) -> EntryHistory:
        h = EntryHistory(
            entry_id=entry_id, target_id=self.target.id, run_id=self.run.id, change_type=change, kind=kind,
            old_rel_path=old_path, new_rel_path=new_path, old_size=old_size, new_size=new_size,
            old_mtime_ns=old_mtime, new_mtime_ns=new_mtime, old_hash=old_hash, new_hash=new_hash,
        )
        self.s.add(h)
        return h

    # ---- 特徵擷取 -----------------------------------------------------

    def _prematch_moves(self, entries: list[Entry]) -> set[int]:
        """新出現的檔案若是索引中某個檔案搬過來的（同一 device + inode，大小、mtime、副檔名都相同），
        沿用它的擷取結果，不再開檔計算 hash；之後的移動配對會用 inode 把兩者併成同一筆，features
        直接留在舊列上。沒有併成同一筆的（例如硬連結）在 _finish_prematched 補上 features。
        條件不夠確定時照常擷取。全量掃描不走這條路（要重讀所有內容）。回傳沿用的 entry id。"""
        if not self.target.inode_stable:
            return set()
        want = {(e.device, e.inode, e.size, e.mtime_ns, e.ext): e for e in entries
                if e.kind == "file" and e.inode and not (e.is_sensitive or e.is_placeholder or e.needs_recheck)}
        if not want:
            return set()
        inodes = sorted({k[1] for k in want})
        reused: set[int] = set()
        for i in range(0, len(inodes), DELETE_CHUNK):
            for src in self.s.execute(select(Entry.id, Entry.device, Entry.inode, Entry.size, Entry.mtime_ns,
                                             Entry.ext, *(getattr(Entry, k) for k in ENTRY_FIELDS)).where(
                Entry.target_id == self.target.id, Entry.inode.in_(inodes[i : i + DELETE_CHUNK]),
                Entry.kind == "file", Entry.extract_sig == self.sig, Entry.hash_xx.is_not(None),
                Entry.is_sensitive.is_(False), Entry.needs_recheck.is_(False),
            ).order_by(Entry.id)).mappings():  # 舊列優先：本輪新增的列可能稍後被併掉，不能當複製來源
                e = want.get((src["device"], src["inode"], src["size"], src["mtime_ns"], src["ext"]))
                if e is None or e.id == src["id"] or e.id in reused:
                    continue
                for k in ENTRY_FIELDS:
                    setattr(e, k, src[k])
                e.extract_sig = self.sig
                h = self.pending_hist.pop(e.id, None)
                if h is not None:
                    h.new_hash = e.hash_xx
                self.prematched[e.id] = src["id"]
                reused.add(e.id)
        return reused

    def _finish_prematched(self) -> None:
        """預配對的檔案若沒有併入它的來源（硬連結，或以 hash 配到另一筆舊列）：從來源複製 features 與內文。"""
        if not self.prematched:
            return
        self.s.flush()
        for new_id, src_id in self.prematched.items():
            dst_id = self.merged.get(new_id, new_id)
            if dst_id == src_id:
                continue  # 併入了來源本身，features 本來就在那裡
            e, src = self.s.get(Entry, dst_id), self.s.get(Entry, src_id)
            if e is None:
                continue
            self._drop_content(dst_id)
            if src is None or src.hash_xx != e.hash_xx:
                e.extract_sig = None  # 來源已不同：下一輪重新擷取
                continue
            for f in self.s.scalars(select(Feature).where(Feature.entry_id == src_id)):
                self.s.add(Feature(entry_id=dst_id, extractor=f.extractor, extractor_version=f.extractor_version,
                                   data=f.data, error=f.error, extracted_at=f.extracted_at))
            text = self.s.get(EntryText, src_id)
            if text is not None:
                self.s.add(EntryText(entry_id=dst_id, text=text.text, chars=text.chars, truncated=text.truncated,
                                     extracted_at=text.extracted_at))
        self.s.flush()

    def _plan_extraction(self, e: Entry, os_path: str, force: bool, changed: bool) -> None:
        if e.is_sensitive:
            # 敏感檔不保留任何內容特徵；若之前（規則變更前）擷取過，一併清除
            self._forget_content(e)
            return
        if e.is_placeholder:  # 讀內容會觸發雲端下載：沒改過就保留檔案仍在本機時擷取的結果
            if changed:
                self._forget_content(e)
            return
        if self.list_only:
            if changed:
                self._defer_content(e)
            return
        if not force and e.extract_sig == self.sig:
            return
        if changed and e.extract_sig is not None:
            # 讀檔前會先 commit 新的大小與時間；此時中斷的話，靠這個標記讓下次掃描重讀，不沿用舊的擷取結果
            self.unread[e.id], e.needs_recheck = e.needs_recheck, True
        meta = FileMeta(e.rel_path, e.name, e.ext, e.size)
        self.jobs.append(Job(e.id, os_path, meta, e.mtime_ns, self.os_root, self.cfg.follow_symlinks))

    def _defer_content(self, e: Entry) -> None:
        """標成待讀（D63）。舊的擷取結果已經不屬於現在的內容，留著的話重複檔、內文搜尋與搬移配對會用錯。"""
        self._forget_content(e)
        e.extract_sig = CONTENT_PENDING
        self.pending_hist.pop(e.id, None)  # 歷史的 new_hash 在補讀時補上

    def _forget_content(self, e: Entry) -> None:
        if e.hash_xx or e.extract_sig:
            self._drop_content(e.id)
            e.hash_xx, e.hash_sha256, e.hash_partial, e.hash_chunk, e.extract_sig = None, None, False, None, None
            e.mime = guess_by_extension(e.name)

    def _flush_jobs(self) -> None:
        """讀檔時不能有未 commit 的寫入：SQLite 只有一把寫入鎖，占著它讀大檔的話，要寫 audit_log 的查詢全部會逾時。
        所以每一批都先 commit、讀完整批，再一起寫入。"""
        jobs, self.jobs = self.jobs, []
        size = self.settings.extract_batch
        for i in range(0, len(jobs), size):
            self._commit()
            self._save_results(list(self.pool.map(
                lambda j: run_job(j, self.extractors, self.opts, self.throttle), jobs[i : i + size])))

    def _save_results(self, results: list[JobResult]) -> None:
        """寫入一批擷取結果。整批讀取 entries、整批刪除舊的與新增新的 features／內文，不逐檔往返。"""
        entries = {e.id: e for e in self.s.scalars(select(Entry).where(Entry.id.in_([r.entry_id for r in results])))}
        stale: list[int] = []  # 擷取過才可能有舊 features / 內文；全新檔案省掉 DELETE
        features: list[dict] = []
        texts: list[dict] = []
        deferred: list[Entry] = []  # 只列清單的掃描留下的：變更歷史還沒有 hash
        now = utcnow()
        for res in results:  # 執行緒只做檔案 I/O；DB 寫入一律在主執行緒
            e = entries.get(res.entry_id)
            if e is None:
                continue
            if e.id in self.unread:
                e.needs_recheck = self.unread.pop(e.id)
            if res.open_error is not None:
                error_type, msg = res.open_error
                if error_type == "vanished":
                    self.run.vanished += 1
                else:
                    self._error(e.rel_path, error_type, f"無法開檔擷取特徵：{msg}")
                # 不變式：extract_sig 為 None 時沒有 features（舊特徵已不對應目前內容）
                if e.extract_sig is not None:
                    stale.append(e.id)
                e.hash_xx, e.hash_sha256, e.hash_partial, e.hash_chunk, e.extract_sig = None, None, False, None, None
                continue
            self.net_streak = 0
            # 擷取設定沒變時 hash 才可比較；不同就是內容變了但大小與 mtime 沒變（只有重讀時才看得到）
            comparable = e.extract_sig == self.sig and e.id not in self.pending_hist and e.hash_xx is not None
            old_hash = e.hash_xx
            for k, v in res.fields.items():
                setattr(e, k, v)
            if any(f.extractor == "hash" and f.error for f in res.features):
                # 舊的 hash 不屬於現在的內容；留著的話重複檔與搬移配對會用錯，之後也不會重讀
                e.hash_xx, e.hash_sha256, e.hash_partial, e.hash_chunk, e.needs_recheck = None, None, False, None, True
            if comparable and e.hash_xx is not None and e.hash_xx != old_hash:
                self._silent_change(e, old_hash)
            if e.extract_sig == CONTENT_PENDING:
                deferred.append(e)
            if e.extract_sig is not None:
                stale.append(e.id)
            if res.text is not None:
                texts.append(dict(entry_id=e.id, text=res.text, chars=len(res.text),
                                  truncated=bool(_feature(res, "content", "truncated")), extracted_at=now))
            for f in res.features:
                features.append(dict(entry_id=e.id, extractor=f.extractor, extractor_version=f.version,
                                     data=f.data, error=f.error, extracted_at=now))
                if f.error:
                    # 訊息可能含檔案內容，掃描紀錄會回傳給 agent：只記錯誤種類，完整訊息在 features.error
                    self._error(e.rel_path, "extractor", f"{f.extractor}: {f.error.partition(':')[0]}")
            e.extract_sig = self.sig
            if res.unstable:
                e.needs_recheck = True
            h = self.pending_hist.pop(e.id, None)
            if h is not None:
                h.new_hash = e.hash_xx
        if deferred:
            self._fill_history(deferred)
        self.s.flush()
        self._drop_content(*stale)
        conn = self.s.connection()
        if features:
            conn.execute(insert(Feature.__table__), features)
        if texts:
            conn.execute(insert(EntryText.__table__), texts)

    def _fill_history(self, entries: list[Entry]) -> None:
        """補上只列清單時寫的變更歷史缺少的 hash；路徑、大小與時間都相同才是同一次變更。"""
        by_id = {e.id: e for e in entries}
        for h in self.s.scalars(select(EntryHistory).where(
                EntryHistory.entry_id.in_(by_id), EntryHistory.target_id == self.target.id,
                EntryHistory.change_type.in_(("added", "modified", "moved")), EntryHistory.new_hash.is_(None))):
            e = by_id[h.entry_id]
            if (h.new_rel_path, h.new_size, h.new_mtime_ns) == (e.rel_path, e.size, e.mtime_ns):
                h.new_hash = e.hash_xx

    def _drop_content(self, *entry_ids: int) -> None:
        """移除擷取結果（features 與內文）；內文刪除會透過觸發器同步清掉全文索引。"""
        for i in range(0, len(entry_ids), DELETE_CHUNK):
            ids = entry_ids[i : i + DELETE_CHUNK]
            for t in (Feature.__table__, EntryText.__table__):
                self.s.connection().execute(delete(t).where(t.c.entry_id.in_(ids)))

    def _silent_change(self, e: Entry, old_hash: str) -> None:
        e.last_changed_run_id = self.run.id
        self._history(
            e.id, "modified", e.kind, old_path=e.rel_path, new_path=e.rel_path,
            old_size=e.size, new_size=e.size, old_mtime=e.mtime_ns, new_mtime=e.mtime_ns,
            old_hash=old_hash, new_hash=e.hash_xx,
        )
        self.run.modified += 1
        self._error(e.rel_path, "content_changed", "內容改變但大小與修改時間未變（可能被保留 mtime 的工具改寫，或位元損壞）")

    def _error(self, rel_path: str, error_type: str, message: str) -> None:
        self.run.errors += 1
        if self.run.errors <= MAX_RUN_ERRORS:
            self.s.add(ScanError(run_id=self.run.id, rel_path=rel_path, error_type=error_type,
                                 message=storable(message)))
        if error_type == "network":
            self.net_streak += 1
            if self.net_streak >= self.cfg.network_error_limit:
                raise ScanAborted(f"網路錯誤連續 {self.net_streak} 次，疑似連線中斷；本次不做任何刪除")

    def _delete_subtrees(self, rel_paths: list[str]) -> int:
        return delete_subtrees(self.s, self.target.id, self.run.id, rel_paths)

    # ---- 收尾 ---------------------------------------------------------

    def _jobs(self, rows: list[Row]) -> list[Job]:
        """索引中的檔案 → 擷取工作。索引存的是正規化後的名稱，每一層都要換回磁碟上的真實名稱。"""
        prefixes = sorted({"/".join(p[:i]) for p in (r.rel_path.split("/") for r in rows) for i in range(1, len(p) + 1)})
        real: dict[str, str] = {}
        for i in range(0, len(prefixes), DELETE_CHUNK):
            for r in self.s.execute(select(Entry.rel_path, Entry.name, Entry.name_raw).where(
                    Entry.target_id == self.target.id, Entry.rel_path.in_(prefixes[i : i + DELETE_CHUNK]))):
                real[r.rel_path] = restore_name(r.name, r.name_raw)
        jobs = []
        for r in rows:
            parts = r.rel_path.split("/")
            os_path = os.path.join(self.os_root, *(real.get("/".join(parts[: i + 1]), p) for i, p in enumerate(parts)))
            jobs.append(Job(r.id, os_path, FileMeta(r.rel_path, r.name, r.ext, r.size), r.mtime_ns, self.os_root,
                            self.cfg.follow_symlinks))
        return jobs

    def _read_move_candidates(self, gone: list[Row]) -> None:
        """只列清單時，搬移靠 inode 配對；認不出來的（NAS 等 inode 不可靠的位置），只讀「大小和某個消失的檔案相同」
        的新檔案來比對 hash，否則搬移會變成刪除與新增，標籤與歷史都接不起來。"""
        if not self.list_only or not self.added_ids:
            return
        lost = [r for r in gone if r.kind == "file" and r.hash_xx and r.size]
        if not lost:
            return
        sizes = {r.size for r in lost}
        by_inode = {(r.device, r.inode, r.size, r.mtime_ns) for r in gone if r.inode} if self.target.inode_stable else set()
        rows, budget = [], MOVE_READ_BYTES
        for i in range(0, len(self.added_ids), DELETE_CHUNK):
            for r in self.s.execute(select(Entry.id, Entry.rel_path, Entry.name, Entry.ext, Entry.size, Entry.mtime_ns,
                                           Entry.device, Entry.inode).where(
                    Entry.id.in_(self.added_ids[i : i + DELETE_CHUNK]), Entry.extract_sig == CONTENT_PENDING)):
                if r.size not in sizes or (r.device, r.inode, r.size, r.mtime_ns) in by_inode:
                    continue
                cost = r.size if r.size <= self.opts.partial_hash_threshold else 3 * self.opts.partial_hash_chunk
                if cost <= budget:
                    budget -= cost
                    rows.append(r)
        jobs = self._jobs(rows)
        size = self.settings.extract_batch
        with ThreadPoolExecutor(max_workers=self.settings.extract_workers, thread_name_prefix="extract") as pool:
            for i in range(0, len(jobs), size):
                self._commit()
                self._save_results(list(pool.map(
                    lambda j: run_job(j, self.extractors, self.opts, self.throttle), jobs[i : i + size])))
        self._commit()

    def _detect_moves(self, gone: list[Row]) -> None:
        """把「消失」（gone，刪除候選與底下所有項目）與「新出現」配對成搬移：沿用舊的 entry id，新列併入舊列。"""
        if not gone or not self.added_ids:
            return
        self.s.flush()
        cols = (Entry.id, Entry.rel_path, Entry.name, Entry.kind, Entry.size, Entry.mtime_ns,
                Entry.hash_xx, Entry.device, Entry.inode, (Entry.extract_sig == CONTENT_PENDING).label("pending"))
        deleted = [Rec(r.id, r.rel_path, r.name, r.kind, r.size, r.mtime_ns, r.hash_xx, r.device, r.inode)
                   for r in gone]
        added = [Rec(*r[:-1], pending=bool(r.pending)) for i in range(0, len(self.added_ids), DELETE_CHUNK)
                 for r in self.s.execute(select(*cols).where(Entry.id.in_(self.added_ids[i : i + DELETE_CHUNK])))]
        matches = match_moves(deleted, added, self.target.inode_stable)
        if not matches:
            return
        old_by_id = {r.id: r for r in deleted}
        new_by_id = {r.id: r for r in added}
        # 由淺到深：父資料夾先併入，子項的 parent_id 才會指到沿用的舊 id
        ordered = sorted(matches, key=lambda m: new_by_id[m.new_id].rel_path.count("/"))
        for i in range(0, len(ordered), DELETE_CHUNK):
            self._apply_moves([(m, old_by_id[m.old_id], new_by_id[m.new_id]) for m in ordered[i : i + DELETE_CHUNK]])
        n = len(matches)
        self.s.expire_all()  # 上面用 core 語句改了 entries，ORM 快取已過時
        self.run.moved += n
        self.run.added -= n

    def _apply_moves(self, moves: list[tuple[Match, Rec, Rec]]) -> None:
        """把一批新列併入舊列。逐步整批執行（executemany），不逐筆往返；步驟的先後有意義。"""
        conn = self.s.connection()
        t, hist = Entry.__table__, EntryHistory.__table__
        ids = [{"old": old.id, "new": new.id} for _, old, new in moves]
        new_ids = [new.id for _, _, new in moves]
        conn.execute(update(t).where(t.c.parent_id == bindparam("new")).values(parent_id=bindparam("old")), ids)
        # 上面先改完父層才讀：同一批裡的子項，parent_id 已經指到沿用的舊 id
        new_rows = {r["id"]: r for r in conn.execute(select(t).where(t.c.id.in_(new_ids))).mappings()}
        self.merged.update((new.id, old.id) for _, old, new in moves)
        # 預配對的檔案沒有自己的擷取結果，舊列上的就是正確的
        content = [x for x in ids if self.prematched.get(x["new"]) != x["old"]]
        if content:
            for model in (Feature, EntryText, EntryTag):  # 擷取結果與標籤跟著沿用的舊 id
                mt = model.__table__
                conn.execute(delete(mt).where(mt.c.entry_id == bindparam("old")), content)
                conn.execute(update(mt).where(mt.c.entry_id == bindparam("new")).values(entry_id=bindparam("old")),
                             content)
        conn.execute(delete(hist).where(hist.c.entry_id.in_(new_ids), hist.c.run_id == self.run.id))
        conn.execute(delete(t).where(t.c.id.in_(new_ids)))  # 先刪新列，舊列才能改成同一個路徑
        cols = [c.name for c in t.c if c.name not in ("id", "first_seen_run_id", "last_changed_run_id")]
        conn.execute(
            update(t).where(t.c.id == bindparam("old"))
            .values(last_changed_run_id=self.run.id, **{c: bindparam(f"v_{c}") for c in cols}),
            [{"old": old.id, **{f"v_{c}": new_rows[new.id][c] for c in cols}} for _, old, new in moves],
        )
        history = []
        for m, old, new in moves:
            common = dict(entry_id=old.id, target_id=self.target.id, run_id=self.run.id, kind=new.kind,
                          old_rel_path=old.rel_path, new_rel_path=new.rel_path, old_size=old.size, new_size=new.size,
                          old_mtime_ns=old.mtime_ns, new_mtime_ns=new.mtime_ns, old_hash=old.hash_xx,
                          new_hash=new.hash_xx, changed_at=utcnow())
            history.append(common | dict(change_type="moved", move_method=m.method, via_parent_move=m.via_parent_move))
            if new.kind == "file" and (
                old.size != new.size or (old.hash_xx and new.hash_xx and old.hash_xx != new.hash_xx)
            ):
                history.append(common | dict(change_type="modified", move_method=None, via_parent_move=False))
        conn.execute(insert(hist), history)

    def _reattach_strays(self) -> dict[str, int]:
        """讓「路徑＝父資料夾的路徑＋名稱」重新成立，回傳改過路徑的最上層項目（rel_path -> id）。

        資料夾搬走時沒有跟著配對到的子項（已被刪除），刪除若要等人工確認就會留在索引裡：父資料夾的路徑變了，
        它的還是舊的。留著舊路徑會擋住之後在該處新增的項目，刪除父資料夾時也會漏掉它。"""
        parent = aliased(Entry)
        expected = case((parent.rel_path == "", Entry.name), else_=parent.rel_path + "/" + Entry.name)
        strays = self.s.execute(
            select(Entry.id, Entry.rel_path, expected.label("new"))
            .join(parent, Entry.parent_id == parent.id)
            .where(Entry.target_id == self.target.id, Entry.rel_path != expected)
            .order_by(Entry.depth.desc(), Entry.id)  # 由深到淺：先移出較深的，改上層路徑時才不會動到它們
        ).all()
        moved: dict[str, int] = {}
        for stray in strays:
            if self.s.scalar(select(Entry.id).where(Entry.target_id == self.target.id, Entry.rel_path == stray.new)):
                self._delete_subtrees([stray.rel_path])  # 位置已被別的項目佔用，比照同路徑被換掉的項目
                continue
            ids = [r.id for r in subtree_rows(self.s, self.target.id, [stray.rel_path])]
            entries = [e for i in range(0, len(ids), DELETE_CHUNK)
                       for e in self.s.scalars(select(Entry).where(Entry.id.in_(ids[i : i + DELETE_CHUNK])))]
            for e in sorted(entries, key=lambda e: (e.depth, e.id)):
                old = e.rel_path
                e.rel_path = stray.new + old[len(stray.rel_path):]
                e.depth = e.rel_path.count("/") + 1
                e.last_changed_run_id = self.run.id
                h = self._history(e.id, "moved", e.kind, old_path=old, new_path=e.rel_path, old_size=e.size,
                                  new_size=e.size, old_mtime=e.mtime_ns, new_mtime=e.mtime_ns,
                                  old_hash=e.hash_xx, new_hash=e.hash_xx)
                h.move_method, h.via_parent_move = "parent", True
                self.run.moved += 1
            self.s.flush()
            moved[stray.new] = stray.id
        return moved

    def _finalize(self, total_before: int) -> None:
        self._commit()  # 以下的比對只讀資料庫，項目很多時會花一些時間，不要占著寫入鎖
        cands = drop_unknown(sorted(self.candidates), self.unknown)
        gone = subtree_rows(self.s, self.target.id, cands)
        self._read_move_candidates(gone)
        self._detect_moves(gone)
        merged = set(self.merged.values())  # 已配對成搬移的不在原路徑了，不列入待刪
        gone = [r for r in gone if r.id not in merged]  # 逐項排除：資料夾搬走了，底下可能還有沒配對到的子項
        self._finish_prematched()
        pending: dict[str, int] = {}
        if is_suspicious(len(gone), total_before, self.cfg.delete_threshold):
            pending = {rel: self.candidates[rel] for rel in cands if self.candidates[rel] not in merged}
            pending |= self._reattach_strays()
        if pending:
            for rel, entry_id in pending.items():
                self.s.add(ScanPendingDeletion(run_id=self.run.id, entry_id=entry_id, rel_path=rel))
            deleted_total = len(subtree_rows(self.s, self.target.id, list(pending)))
            self.run.pending_deletions = deleted_total
            self.run.status = "suspicious"
            self.run.notes = (
                f"刪除 {deleted_total} / {total_before} 筆，超過門檻 {self.cfg.delete_threshold:.0%}；"
                f"確認後執行 fileatlas runs approve {self.run.id}"
            )
        else:
            self.run.deleted = _delete_rows(self.s, self.target.id, self.run.id, gone)
            self.run.status = "succeeded"
        if self.run.errors > MAX_RUN_ERRORS:
            kept = f"錯誤共 {self.run.errors} 筆，只保留前 {MAX_RUN_ERRORS} 筆"
            self.run.notes = f"{self.run.notes}；{kept}" if self.run.notes else kept
        recompute_aggregates(self.s, self.target.id)
        recompute_rule_tags(self.s, self.target.id, self.cfg)
        self.run.finished_at = utcnow()
        self._hold_lock()  # 已被別人放行時整批 rollback，不會把狀態改回成功
        self.s.commit()



# ---- 可重用的 DB 操作（runs approve 也會用到） ---------------------------


def subtree_rows(s: Session, target_id: int, rel_paths: list[str]) -> list[Row]:
    """這些項目與底下所有子項，依 rel_paths 的順序、由深到淺排列。沿 parent_id 逐層整批查，不逐一以路徑前綴查：
    PostgreSQL 的前綴比對用不到索引，每個資料夾都會掃過整個 target。
    「路徑＝父資料夾的路徑＋名稱」成立時（_reattach_strays 保證）兩種查法的結果相同。"""
    q = select(Entry.id, Entry.parent_id, Entry.rel_path, Entry.name, Entry.kind, Entry.size, Entry.mtime_ns,
               Entry.hash_xx, Entry.device, Entry.inode, Entry.depth).where(Entry.target_id == target_id)
    order = {rel: i for i, rel in enumerate(rel_paths)}
    group: dict[int, int] = {}  # entry id -> 屬於第幾個 rel_path
    out: list[Row] = []
    level = [r for i in range(0, len(rel_paths), DELETE_CHUNK)
             for r in s.execute(q.where(Entry.rel_path.in_(rel_paths[i : i + DELETE_CHUNK])))]
    group.update((r.id, order[r.rel_path]) for r in level)
    while level:
        out += level
        dirs = [r.id for r in level if r.kind == "dir"]
        level = []
        for i in range(0, len(dirs), DELETE_CHUNK):
            for r in s.execute(q.where(Entry.parent_id.in_(dirs[i : i + DELETE_CHUNK]))):
                if r.id not in group:  # rel_paths 互相包含時不重複計算
                    group[r.id] = group[r.parent_id]
                    level.append(r)
    out.sort(key=lambda r: (group[r.id], -r.depth, r.parent_id or 0, r.id))
    return out


def _delete_rows(s: Session, target_id: int, run_id: int | None, rows: list[Row],
                 change_type: str = "deleted", plan_id: int | None = None) -> int:
    """從索引移除這些列並寫入歷史。底下的子項必須一併列出；由深到淺刪除以滿足 parent 外鍵。"""
    s.flush()  # 先寫入 session 中較早的歷史，流水號才會依發生順序
    if rows:
        s.connection().execute(insert(EntryHistory.__table__), [
            {"entry_id": r.id, "target_id": target_id, "run_id": run_id, "plan_id": plan_id,
             "change_type": change_type, "kind": r.kind, "old_rel_path": r.rel_path, "old_size": r.size,
             "old_mtime_ns": r.mtime_ns, "old_hash": r.hash_xx}
            for r in rows
        ])
    ids = [r.id for r in sorted(rows, key=lambda r: -r.depth)]
    for i in range(0, len(ids), DELETE_CHUNK):
        s.execute(delete(Entry).where(Entry.id.in_(ids[i : i + DELETE_CHUNK])))
    return len(rows)


def delete_subtrees(s: Session, target_id: int, run_id: int | None, rel_paths: list[str],
                    change_type: str = "deleted", plan_id: int | None = None) -> int:
    """從索引移除多棵子樹並寫入歷史（掃描：deleted；Executor 移入隔離區：quarantined）。"""
    return _delete_rows(s, target_id, run_id, subtree_rows(s, target_id, rel_paths), change_type, plan_id)


def recompute_aggregates(s: Session, target_id: int) -> None:
    """由下而上重算每個資料夾的 subtree_size / files / dirs。"""
    rows = s.execute(
        select(Entry.id, Entry.parent_id, Entry.kind, Entry.size, Entry.depth)
        .where(Entry.target_id == target_id)
        .order_by(Entry.depth.desc(), Entry.parent_id, Entry.id)
    ).all()
    agg: dict[int, list[int]] = {r.id: [0, 0, 0] for r in rows if r.kind == "dir"}
    for r in rows:
        if r.parent_id is None or r.parent_id not in agg:
            continue
        p = agg[r.parent_id]
        if r.kind == "dir":
            size, files, dirs = agg[r.id]
            p[0] += size
            p[1] += files
            p[2] += dirs + 1
        elif r.kind == "file":
            p[0] += r.size
            p[1] += 1
    if agg:
        s.execute(
            update(Entry),
            [{"id": i, "subtree_size": min(v[0], MAX_BIGINT), "subtree_files": v[1], "subtree_dirs": v[2]}
             for i, v in agg.items()],
        )
