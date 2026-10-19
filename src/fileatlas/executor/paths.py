"""rel_path → 磁碟上的真實路徑（還原 NFD 等原始名稱），以及「不得逃出根目錄」的檢查。"""

from __future__ import annotations

import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.platform.fs import IS_WINDOWS, to_os_path
from fileatlas.platform.names import restore_name
from fileatlas.store.models import Entry


def components(s: Session, target_id: int, rel: str) -> list[str]:
    """rel_path 的每一段換成磁碟上的真實名稱；不在索引中的段落（本 Plan 新建）照字面使用。"""
    parts = rel.split("/") if rel else []
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    real = {
        r.rel_path: restore_name(r.name, r.name_raw)
        for r in s.execute(select(Entry.rel_path, Entry.name, Entry.name_raw)
                           .where(Entry.target_id == target_id, Entry.rel_path.in_(prefixes)))
    }
    return [real.get(p, parts[i]) for i, p in enumerate(prefixes)]


def absolute(root: str, parts: list[str], long_prefix: bool = False) -> str:
    """組出絕對路徑。Windows 上 long_prefix=True（或超過 240 字元）時加 \\\\?\\ 前綴。"""
    path = os.path.join(root, *parts)
    return to_os_path(path) if IS_WINDOWS and (long_prefix or len(path) > 240) else path


def real_path(s: Session, target_id: int, root: str, rel: str) -> str:
    return absolute(root, components(s, target_id, rel), long_prefix=True)


def _plain(path: str) -> str:
    """去掉 Windows 長路徑前綴，讓 \\\\?\\C:\\x 與 C:\\x 能互相比較。"""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def is_within(root: str, path: str) -> bool:
    """path 解析 symlink / junction 後是否仍在 root 底下，防止經由連結把檔案搬出被管理的目錄。"""
    r = os.path.normcase(_plain(os.path.realpath(_plain(root))))
    p = os.path.normcase(_plain(os.path.realpath(_plain(path))))
    try:
        return os.path.commonpath([r, p]) == r
    except ValueError:  # 不同磁碟機
        return False
