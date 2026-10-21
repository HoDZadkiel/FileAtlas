"""單一 worker 租約：同一個資料庫同一時間只能有一個 worker 在排程、掃描與執行 Plan。

取得與續約都用條件更新，SQLite 與 PostgreSQL 行為相同，不依賴 advisory lock。
心跳超過 LEASE_TTL 視為前一個 worker 已中斷，新的 worker 才能接手。
"""

from __future__ import annotations

import os
import secrets
import socket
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


def new_holder_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"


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
