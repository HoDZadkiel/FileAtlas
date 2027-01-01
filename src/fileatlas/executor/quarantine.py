"""隔離區管理（只由 CLI 呼叫）。purge 會真正刪除檔案；另一條真正刪除的路徑是永久移除（D42，runner.py）。"""

from __future__ import annotations

import os
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings
from fileatlas.executor import fsops
from fileatlas.executor.paths import FolderItem
from fileatlas.executor.runner import ExecutorError, OpFailed, _Context, check_quarantined, keep_rest, restore_item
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
    target = s.get(ScanTarget, item.target_id)
    try:
        ctx = _Context(s, settings, target, s.get(Plan, item.plan_id))
    except KeyError as exc:  # 沒有設定就不知道根目錄與規則；批次清除時不能擋住其他 target 的項目
        raise OpFailed(f"設定檔中沒有 target「{target.name}」，無法處理 #{item.id}；請先把它加回設定") from exc
    try:
        ctx.check_mounts()
    except ExecutorError as exc:
        raise OpFailed(str(exc)) from exc
    return ctx


def restore(sf: sessionmaker[Session], settings: Settings, item_id: int, accept_unverified: bool = False) -> str:
    """搬回原路徑（原路徑已有東西時中止），再重新掃描該 target 讓它回到索引。
    accept_unverified：使用者已自行確認，沒有完整內容紀錄的項目也還原。"""
    from fileatlas.surveyor.runner import ScanRunner

    with sf() as s:
        item = s.get(QuarantineItem, item_id)
        if item is None:
            raise OpFailed(f"找不到隔離項目 {item_id}")
        ctx = _ctx(s, settings, item)
        ctx.accept_unverified = accept_unverified
        try:
            restore_item(ctx, item)
            s.commit()
        except Exception as exc:  # 沒有記下已還原，檔案就要回到隔離區，否則之後找不到它
            s.rollback()
            if note := ctx.put_back():
                raise OpFailed(f"還原失敗{note}") from exc
            if isinstance(exc, fsops.FsOpError):
                raise OpFailed(str(exc)) from exc
            raise
        target = s.get(ScanTarget, item.target_id)
        s.refresh(target)
    if target.enabled:  # 停用的 target 不能掃描；檔案已經還原，重新啟用後的掃描會讓它回到索引
        ScanRunner(sf, settings).run(target.name, trigger="executor")
    return target.name


def verify(s: Session, settings: Settings, item: QuarantineItem) -> list[FolderItem] | None:
    """確認內容與移入時相同；回傳比對過的資料夾內容（沒有紀錄可以比對，或不是資料夾時為 None）。"""
    ctx = _ctx(s, settings, item)
    check_quarantined(ctx, item, "刪除")
    return ctx.items if item.hash else None


def purge(s: Session, settings: Settings, item: QuarantineItem) -> bool:
    """真正刪除。磁碟上已經沒有這個項目時（例如手動刪除）只把紀錄標為已清除，回傳 False。"""
    if item.restored_at or item.purged_at:
        raise OpFailed(f"隔離項目 {item.id} 已還原或已清除")
    ctx = _ctx(s, settings, item)
    path, root = ctx.path(item.quarantine_rel_path), ctx.path("")
    # 隔離區根目錄取自項目移入時的路徑（之後改過 quarantine_dir 的舊項目也能清除）
    root_rel = item.quarantine_rel_path.removesuffix(f"/{item.plan_id}/{item.original_rel_path}")
    if root_rel == item.quarantine_rel_path:
        raise OpFailed(f"#{item.id} 的隔離路徑格式不符，拒絕刪除：{item.quarantine_rel_path}")
    try:
        fsops.refuse_links(os.path.dirname(path), root)  # 比對內容之前先確認，不去讀連結另一端的檔案
        if _missing(path):  # _ctx 已確認掛載還在
            item.purged_at = utcnow()
            s.commit()
            return False
        st = os.lstat(path)  # 比對之前取得：刪除的必須是比對過的那一個
        before = verify(s, settings, item)
        try:
            fsops.purge_path(path, ctx.path(f"{root_rel}/{item.plan_id}"), root, st, ctx.cfg.inode_stable)
        except (fsops.FsOpError, OSError):
            if before is not None:  # 可能已刪除一部分
                keep_rest(item, path, before)
                s.commit()
            raise
    except fsops.FsOpError as exc:
        raise OpFailed(f"#{item.id} {exc}") from exc
    item.purged_at = utcnow()
    s.commit()
    return True


def _missing(path: str) -> bool:
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    return False  # 其他錯誤照樣拋出：讀不到不等於不存在
