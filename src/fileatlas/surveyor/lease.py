"""單一 worker 租約：同一個資料庫同一時間只能有一個 worker 在排程、掃描與執行 Plan。

取得與續約都用條件更新，SQLite 與 PostgreSQL 行為相同，不依賴 advisory lock。
心跳超過 LEASE_TTL 視為前一個 worker 已中斷，新的 worker 才能接手。
持有者在同一台電腦、同一個 PID 命名空間且行程已不存在時（例如 Windows 以 `schtasks /End`
強制結束常駐服務、行程當掉），不必等 LEASE_TTL 就能接手。
"""

from __future__ import annotations

import os
import secrets
import socket
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fileatlas.store.models import WorkerLease, utcnow

LEASE_TTL = timedelta(minutes=2)
RENEW_SECONDS = 30  # 續約間隔，需遠小於 LEASE_TTL
_ROW = 1


class LeaseHeld(Exception):
    """另一個 worker 持有有效的租約。"""


@dataclass(frozen=True, slots=True)
class LeaseInfo:
    holder: str | None
    heartbeat_at: datetime | None


def _pid_namespace() -> str:
    """同一個值才能用 PID 判斷行程是否存在；Linux 容器有自己的 PID 命名空間，主機名稱可能與主機相同。"""
    if sys.platform.startswith("linux"):
        try:
            return "linux-" + os.readlink("/proc/self/ns/pid").strip("pid:[]")
        except OSError:
            return "linux-unknown"
    return sys.platform


def new_holder_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}:{_pid_namespace()}"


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
    """持有者是否為這台電腦、同一個 PID 命名空間裡已經結束的行程。格式不符（舊版或測試用）一律 False。"""
    parts = (holder or "").split(":")
    if len(parts) != 4 or not parts[1].isdigit():
        return False
    host, pid, _, ns = parts
    return host == socket.gethostname() and ns == _pid_namespace() and int(pid) != os.getpid() \
        and not pid_alive(int(pid))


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
