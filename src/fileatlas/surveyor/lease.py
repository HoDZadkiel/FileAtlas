"""執行中的行程是否還活著：worker 租約，以及掃描的持有者與心跳。

單一 worker 租約：同一個資料庫同一時間只能有一個 worker 在排程、掃描與執行 Plan。

取得與續約都用條件更新，SQLite 與 PostgreSQL 行為相同，不依賴 advisory lock。
心跳超過 LEASE_TTL 視為前一個 worker 已中斷，新的 worker 才能接手。
持有者在同一台電腦、同一個 PID 命名空間且行程已不存在時（例如 Windows 以 `schtasks /End`
強制結束常駐服務、行程當掉），不必等 LEASE_TTL 就能接手。持有者的 PID 與自己相同、卻不是本行程
（行程代號不同）時也一樣：容器重新啟動後新舊 worker 都是 PID 1，主機名稱（容器 id）與 PID 命名空間
編號也可能不變（編號是 inode，舊命名空間結束後會被重用），同一個命名空間裡同一個 PID 只會是本行程。

掃描（worker 或 CLI 的 `fileatlas scan`）在 scan_runs 記下持有者與心跳，用同樣的規則判斷是否已中斷。
"""

from __future__ import annotations

import os
import secrets
import socket
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from fileatlas.store.models import ScanRun, WorkerLease, utcnow

LEASE_TTL = timedelta(minutes=2)
RENEW_SECONDS = 30  # 續約間隔，需遠小於 LEASE_TTL
# 心跳超過這個時間：持有者已錯過兩次續約，多半已經停止。啟動時遇到這種租約就等它過期，
# 不要立刻結束（Docker、systemd 會一直重新啟動）
STALE_AFTER = timedelta(seconds=RENEW_SECONDS * 2)
# 本行程的代號：持有者代號的第三段為「行程代號.隨機碼[.啟動時間]」，用來分辨 PID 相同的前一個行程
_PROCESS_TOKEN = secrets.token_hex(4)
_ROW = 1
# 沒有心跳的 run（升級前開始的掃描）：開始超過這個時間才視為中斷
LEGACY_SCAN_TTL = timedelta(hours=24)
# PostgreSQL 上判斷掃描是否中斷時，等那一列的鎖最多多久（掃描只在 commit 前短暫鎖住它）
SCAN_LOCK_WAIT_MS = 3000


class LeaseHeld(Exception):
    """另一個 worker 持有有效的租約。"""


@dataclass(frozen=True, slots=True)
class LeaseInfo:
    holder: str | None
    heartbeat_at: datetime | None


def _pid_namespace() -> str:
    """同一個值才能用 PID 判斷行程是否存在；Linux 容器有自己的 PID 命名空間，主機名稱可能與主機相同。
    編號是命名空間的 inode：同時存在的命名空間不會相同，但結束後會被重用（容器重啟後可能和之前一樣），
    所以相同編號只代表「現在用 PID 判斷是準的」，不代表是同一次啟動。"""
    if sys.platform.startswith("linux"):
        try:
            return "linux-" + os.readlink("/proc/self/ns/pid").strip("pid:[]")
        except OSError:
            return "linux-unknown"
    return sys.platform


def _start_ticks(pid: int) -> str | None:
    """Linux：行程的啟動時間（開機後的 clock tick，/proc/<pid>/stat 第 22 欄）；讀不到或不是 Linux 時回傳 None。
    PID 會被重用（重新開機、容器重啟後尤其常見），PID 相同但啟動時間不同就不是同一個行程。"""
    if not sys.platform.startswith("linux"):
        return None
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read().decode("ascii", "replace")
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def new_holder_id() -> str:
    token = f"{_PROCESS_TOKEN}.{secrets.token_hex(4)}"
    start = _start_ticks(os.getpid())
    if start is not None:
        token += f".{start}"
    return f"{socket.gethostname()}:{os.getpid()}:{token}:{_pid_namespace()}"


def pid_alive(pid: int) -> bool:
    """行程是否存在；無法判斷時當成存在（寧可等 LEASE_TTL，也不要讓兩個 worker 同時執行）。"""
    if pid <= 0:
        return True
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER：沒有這個 PID
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # PermissionError 等：行程存在但屬於別人
        return True
    return True


def _dead_local_holder(holder: str | None) -> bool:
    """持有者是否為這台電腦、同一個 PID 命名空間裡已經結束的行程。格式不符（舊版或測試用）一律 False。
    PID 與本行程相同時看行程代號：不是本行程的代號，就是用過同一個 PID 的前一個行程（容器重啟後的 PID 1）。
    Linux 上另外比對啟動時間：那個 PID 現在是另一個行程（重新開機或容器重啟後被重用）也算已結束。"""
    parts = (holder or "").split(":")
    if len(parts) != 4 or not parts[1].isdigit():
        return False
    host, pid, token, ns = parts
    if host != socket.gethostname() or ns != _pid_namespace():
        return False
    fields = token.split(".")
    if int(pid) == os.getpid():
        return fields[0] != _PROCESS_TOKEN
    if len(fields) == 3:
        now_start = _start_ticks(int(pid))
        if now_start is not None:
            return now_start != fields[2]
    return not pid_alive(int(pid))


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def acquire(s: Session, holder: str, now: datetime | None = None) -> None:
    """取得租約；另一個 worker 的心跳仍在 LEASE_TTL 內時引發 LeaseHeld。"""
    now = now or utcnow()
    res = s.execute(update(WorkerLease).where(
        WorkerLease.id == _ROW,
        or_(WorkerLease.holder.is_(None), WorkerLease.holder == holder,
            WorkerLease.heartbeat_at.is_(None), WorkerLease.heartbeat_at < now - LEASE_TTL),
    ).values(holder=holder, started_at=now, heartbeat_at=now))
    if res.rowcount == 1:
        s.commit()
        return
    if s.get(WorkerLease, _ROW) is None:
        s.add(WorkerLease(id=_ROW, holder=holder, started_at=now, heartbeat_at=now))
        try:
            s.commit()
            return
        except IntegrityError:  # 另一個 worker 同時建立了這一列
            s.rollback()
    s.rollback()
    cur = info(s)
    if _dead_local_holder(cur.holder):
        res = s.execute(update(WorkerLease).where(WorkerLease.id == _ROW, WorkerLease.holder == cur.holder)
                        .values(holder=holder, started_at=now, heartbeat_at=now))
        s.commit()
        if res.rowcount == 1:
            return
        cur = info(s)  # 同時有別的 worker 先接手了
    beat = f"{cur.heartbeat_at:%Y-%m-%d %H:%M:%S} UTC" if cur.heartbeat_at else "-"
    raise LeaseHeld(f"已有 worker 在執行（{cur.holder}，最後心跳 {beat}）；同一個資料庫只能有一個 worker。"
                    f"若確定該 worker 已停止，請等候 {int(LEASE_TTL.total_seconds())} 秒後再試")


def acquire_waiting(s: Session, holder: str, sleep=time.sleep, log=None) -> None:
    """取得租約；目前的持有者已錯過續約（心跳超過 STALE_AFTER）時等它過期再接手，而不是立刻引發 LeaseHeld。
    心跳仍新（另一個 worker 確實在執行）、或等待期間持有者又續約了，照舊引發 LeaseHeld。"""
    warned = False
    while True:
        try:
            acquire(s, holder)
            return
        except LeaseHeld:
            cur = info(s)
            now = utcnow()
            if cur.heartbeat_at is None or now - cur.heartbeat_at <= STALE_AFTER:
                raise
            if log is not None and not warned:
                log.warning("上一個 worker（%s）已 %s 秒沒有續約，等候租約過期後接手",
                            cur.holder, int((now - cur.heartbeat_at).total_seconds()))
                warned = True
            left = (cur.heartbeat_at + LEASE_TTL - now).total_seconds()
            sleep(min(max(left, 0) + 1, 10))


def renew(s: Session, holder: str, now: datetime | None = None) -> bool:
    """續約；租約已被別人接手（例如本行程卡住太久）時回傳 False。"""
    res = s.execute(update(WorkerLease).where(WorkerLease.id == _ROW, WorkerLease.holder == holder)
                    .values(heartbeat_at=now or utcnow()))
    s.commit()
    return res.rowcount == 1


def release(s: Session, holder: str) -> None:
    s.execute(update(WorkerLease).where(WorkerLease.id == _ROW, WorkerLease.holder == holder)
              .values(holder=None, heartbeat_at=None))
    s.commit()


def info(s: Session) -> LeaseInfo:
    s.expire_all()
    row = s.get(WorkerLease, _ROW)
    return LeaseInfo(None, None) if row is None else LeaseInfo(row.holder, _aware(row.heartbeat_at))


def worker_running(s: Session) -> bool:
    """服務（worker）是否正在執行。被強制結束而來不及釋放的租約不算。"""
    cur = info(s)
    return (cur.holder is not None and cur.heartbeat_at is not None and utcnow() - cur.heartbeat_at <= LEASE_TTL
            and not _dead_local_holder(cur.holder))


# ---- 掃描 ---------------------------------------------------------------


def _scan_interrupted(holder: str | None, heartbeat: datetime | None, started: datetime | None, now: datetime) -> bool:
    if _dead_local_holder(holder):
        return True
    if heartbeat is not None:
        return now - _aware(heartbeat) > LEASE_TTL
    return started is not None and now - _aware(started) > LEGACY_SCAN_TTL


def release_interrupted_scans(s: Session, target_id: int | None = None, now: datetime | None = None) -> list[int]:
    """把行程已中斷、卡在 running 的 run 標為 failed 並 commit，釋放 target；回傳這些 run 的 id。"""
    now = now or utcnow()
    q = select(ScanRun.id, ScanRun.holder, ScanRun.heartbeat_at, ScanRun.started_at).where(ScanRun.status == "running")
    if target_id is not None:
        q = q.where(ScanRun.target_id == target_id)
    freed = []
    for run_id, holder, heartbeat, started in s.execute(q).all():
        if not _scan_interrupted(holder, heartbeat, started, now):
            continue
        same = ScanRun.heartbeat_at.is_(None) if heartbeat is None else ScanRun.heartbeat_at == heartbeat
        try:  # 條件更新：判斷之後心跳又動了，代表還活著
            if s.get_bind().dialect.name == "postgresql":
                # 這一列被掃描交易鎖住（正要 commit）就是還活著：不要讓 worker 的 tick 一直等鎖
                s.execute(text(f"SET LOCAL lock_timeout = '{SCAN_LOCK_WAIT_MS}ms'"))
            res = s.execute(update(ScanRun).where(ScanRun.id == run_id, ScanRun.status == "running", same)
                            .values(status="failed", finished_at=now, notes="執行掃描的行程已中斷")
                            .execution_options(synchronize_session=False))
            s.commit()
        except OperationalError:  # 寫入鎖（SQLite）或這一列的鎖（PG）一直被占用：很可能就是那次掃描還在寫入，下次再判斷
            s.rollback()
            continue
        if res.rowcount == 1:
            freed.append(run_id)
    return freed


def beat_scan(s: Session, run_id: int, **values) -> bool:
    """更新掃描的心跳（不 commit），可一併寫入 values（計數、狀態）；run 已不是 running（被別人判定中斷）
    時回傳 False。PostgreSQL 上這個更新會鎖住該列到 commit，所以要緊接著 commit。"""
    return s.execute(update(ScanRun).where(ScanRun.id == run_id, ScanRun.status == "running")
                     .values(heartbeat_at=utcnow(), **values)
                     .execution_options(synchronize_session=False)).rowcount == 1
