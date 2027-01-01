"""項目的參考值（seal）：Executor 在搬動之前、項目還在原位時記下，之後用來確認是不是同一個項目。

搬進隔離區或目的地之後，能寫入那裡的人不一定能寫入原位置。參考值要是在搬過去之後才計算，或只有大小、修改時間
與 xxh3，換過的內容就可能被放回原位。所以在來源端計算，並在搬動之前先寫進資料庫，中斷復原時也用同一份。

內容用 SHA-256。成本有上限（HASH_BYTES、HASH_FILES）：超過、有讀不到的檔案、有雲端佔位檔（讀取會觸發下載）或
敏感檔（不擷取內容特徵）時只記大小、時間與連結目標（hashed=False），還原時由使用者確認。搬移與改名時，超過
partial_hash_threshold 的檔案也不記：那種大小只取樣比對，為了記下來而整個讀取會讓搬移變慢。

存放的格式（JSON）：
- 檔案：{"kind": "file", "ino", "sha256": 十六進位或 null}
- 連結：{"kind": "symlink", "ino", "to": 指向的位置}
- 資料夾：{"kind": "dir", "ino"}；再加 meta（舊版只有移入隔離區的才加）：items_digest、hashed、count、bytes、main、all
  main 是一般項目的指紋，all 再包含系統自動產生的項目：只有後者不同時，多出來的可能只是打開資料夾的結果，也可能不是
只記 inode，不記 device：device 編號在重新掛載後可能改變。
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable

from fileatlas.executor.fsops import is_link_stat
from fileatlas.executor.paths import FolderItem, items_digest
from fileatlas.platform.fs import SF_DATALESS, WIN_PLACEHOLDER_ATTRS

# 移除或搬移一個項目時最多讀取的內容。一般磁碟與 Gigabit NAS 約一到兩分鐘；心跳由背景執行緒更新，不會被當成中斷
HASH_BYTES = 8 * 1024**3
HASH_FILES = 20_000


def affordable(sizes: list[int]) -> bool:
    return len(sizes) <= HASH_FILES and sum(sizes) <= HASH_BYTES


def is_placeholder(st: os.stat_result) -> bool:
    return bool((getattr(st, "st_file_attributes", 0) or 0) & WIN_PLACEHOLDER_ATTRS
                or (getattr(st, "st_flags", 0) or 0) & SF_DATALESS)


def _ino(st: os.stat_result) -> str | None:
    return str(st.st_ino) if st.st_ino else None


def file_seal(st: os.stat_result, sha256: str | None) -> dict:
    return {"kind": "file", "ino": _ino(st), "sha256": sha256}


def link_seal(path: str, st: os.stat_result) -> dict:
    return {"kind": "symlink", "ino": _ino(st), "to": os.readlink(path)}


def folder_seal(st: os.stat_result, items: list[FolderItem] | None = None, hashes: dict[str, str] | None = None) -> dict:
    """items：搬動前的內容；hashes：每個檔案的 SHA-256（rel → 十六進位），None＝沒有全部讀過。"""
    seal = {"kind": "dir", "ino": _ino(st)}
    if items is None:
        return seal
    return {**seal, "meta": items_digest(items), "hashed": hashes is not None, **_size(items),
            "main": _digest([i for i in items if not i.junk], hashes or {}), "all": _digest(items, hashes or {})}


def same_inode(seal: dict | None, st: os.stat_result, stable: bool) -> bool | None:
    """None＝無法判斷（沒有紀錄，或檔案系統的 inode 不可靠）。"""
    if not seal or not stable or not seal.get("ino") or not st.st_ino:
        return None
    return seal["ino"] == _ino(st)


def compare_folder(seal: dict, items: list[FolderItem], sha256: Callable[[FolderItem], str]) -> str | None:
    """和移入時相同時回 None；不同時回 "changed"（一般項目不同）、"extra"（只有系統自動產生的項目不同）
    或 "unread"（看得到的都相同，但當時沒有讀取內容）。"""
    main = [i for i in items if not i.junk]
    if items_digest(items) != seal["meta"]:  # 不必讀內容就看得出來
        return "changed"
    hashes = {i.rel: sha256(i) for i in main if _is_file(i)} if seal["hashed"] else {}
    if _digest(main, hashes) != seal["main"]:
        return "changed"
    if _size(items) != {k: seal[k] for k in ("count", "bytes")}:
        return "extra"
    if seal["hashed"]:
        hashes |= {i.rel: sha256(i) for i in items if i.junk and _is_file(i)}
    if _digest(items, hashes) != seal["all"]:
        return "extra"
    return None if seal["hashed"] else "unread"


def _is_file(i: FolderItem) -> bool:
    return stat.S_ISREG(i.st.st_mode)


def _size(items: list[FolderItem]) -> dict:
    return {"count": len(items), "bytes": sum(i.st.st_size for i in items if _is_file(i))}


def _digest(items: list[FolderItem], hashes: dict[str, str]) -> str:
    rows = sorted([*i.row(), os.readlink(i.full) if is_link_stat(i.st) else hashes.get(i.rel)] for i in items)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()
