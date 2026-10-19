"""隔離區管理（只由 CLI 呼叫）。purge 是 FileAtlas 中唯一會真正刪除檔案的動作。"""

from __future__ import annotations

from datetime import UTC

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import QUARANTINE_DIR, Settings
from fileatlas.executor import fsops
from fileatlas.executor.runner import OpFailed, _Context, restore_item
from fileatlas.store.models import Plan, QuarantineItem, ScanTarget, utcnow


def list_items(s: Session, target: str | None = None, include_done: bool = False) -> list[tuple[QuarantineItem, str]]:
    q = select(QuarantineItem, ScanTarget.name).join(ScanTarget).order_by(QuarantineItem.id)
    if target:
        q = q.where(ScanTarget.name == target)
    if not include_done:
        q = q.where(QuarantineItem.restored_at.is_(None), QuarantineItem.purged_at.is_(None))
    return [(item, name) for item, name in s.execute(q)]


def is_expired(item: QuarantineItem) -> bool:
    exp = item.expires_at if item.expires_at.tzinfo else item.expires_at.replace(tzinfo=UTC)
    return exp <= utcnow()


def _ctx(s: Session, settings: Settings, item: QuarantineItem) -> _Context:
    return _Context(s, settings, s.get(ScanTarget, item.target_id), s.get(Plan, item.plan_id))


def restore(sf: sessionmaker[Session], settings: Settings, item_id: int) -> str:
    """搬回原路徑（原路徑已有東西時中止），再重新掃描該 target 讓它回到索引。"""
    from fileatlas.surveyor.runner import ScanRunner

    with sf() as s:
        item = s.get(QuarantineItem, item_id)
        if item is None:
            raise OpFailed(f"找不到隔離項目 {item_id}")
        restore_item(_ctx(s, settings, item), item)
        s.commit()
        target = s.get(ScanTarget, item.target_id).name
    ScanRunner(sf, settings).run(target, trigger="executor")
    return target


def purge(s: Session, settings: Settings, item: QuarantineItem) -> None:
    if item.restored_at or item.purged_at:
        raise OpFailed(f"隔離項目 {item.id} 已還原或已清除")
    ctx = _ctx(s, settings, item)
    path = ctx.path(item.quarantine_rel_path)
    fsops.purge_path(path, ctx.path(QUARANTINE_DIR))
    item.purged_at = utcnow()
    s.commit()
