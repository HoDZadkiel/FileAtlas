"""隔離區管理（只由 CLI 呼叫）。purge 會真正刪除檔案；另一條真正刪除的路徑是永久移除（D42，runner.py）。"""

from __future__ import annotations

import os
import stat
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings
from fileatlas.executor import fsops
from fileatlas.executor.paths import folder_digest
from fileatlas.executor.runner import ExecutorError, OpFailed, _Context, restore_item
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
    ctx = _Context(s, settings, s.get(ScanTarget, item.target_id), s.get(Plan, item.plan_id))
    try:
        ctx.check_mounts()
    except ExecutorError as exc:
        raise OpFailed(str(exc)) from exc
    return ctx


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


def verify(s: Session, settings: Settings, item: QuarantineItem) -> None:
    """確認隔離區中的項目仍是當初移入的那一個：存在、類型相同；檔案的大小與 hash 也相同，
    資料夾底下的項目（路徑、類型、大小、修改時間）也相同（D28）。"""
    ctx = _ctx(s, settings, item)
    path = ctx.path(item.quarantine_rel_path)
    if not os.path.lexists(path):
        raise OpFailed(f"隔離區中找不到 #{item.id}：{item.quarantine_rel_path}")
    if item.kind == "dir":
        if not os.path.isdir(path) or os.path.islink(path):
            raise OpFailed(f"#{item.id} 已不是資料夾，拒絕刪除")
        if item.hash and folder_digest(path) != item.hash:  # NULL：舊版移入的，沒有紀錄可以比對
            raise OpFailed(f"#{item.id} 的內容與移入時不同（有檔案被新增、修改或刪除），拒絕刪除："
                           f"{item.quarantine_rel_path}。請先把要保留的檔案移走，再手動刪除這個資料夾")
        return
    st = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode) or (item.size is not None and st.st_size != item.size):
        raise OpFailed(f"#{item.id} 的大小與移入時不同，拒絕刪除：{item.quarantine_rel_path}")
    if item.hash and ctx.file_hash(path, st.st_size, item.hash_partial) != item.hash:
        raise OpFailed(f"#{item.id} 的內容與移入時不同（hash 不符），拒絕刪除：{item.quarantine_rel_path}")


def purge(s: Session, settings: Settings, item: QuarantineItem) -> None:
    if item.restored_at or item.purged_at:
        raise OpFailed(f"隔離項目 {item.id} 已還原或已清除")
    verify(s, settings, item)
    ctx = _ctx(s, settings, item)
    path = ctx.path(item.quarantine_rel_path)
    # 隔離區根目錄取自項目移入時的路徑（之後改過 quarantine_dir 的舊項目也能清除）
    root_rel = item.quarantine_rel_path.removesuffix(f"/{item.plan_id}/{item.original_rel_path}")
    if root_rel == item.quarantine_rel_path:
        raise OpFailed(f"#{item.id} 的隔離路徑格式不符，拒絕刪除：{item.quarantine_rel_path}")
    try:
        fsops.purge_path(path, ctx.path(f"{root_rel}/{item.plan_id}"))
    except OSError:
        if item.kind == "dir" and item.hash and os.path.isdir(path):  # 可能已刪除一部分：以剩下的為準，才能重試
            item.hash = folder_digest(path)
            s.commit()
        raise
    item.purged_at = utcnow()
    s.commit()
