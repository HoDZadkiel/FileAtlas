"""資料夾底下內容的查詢：指紋（永久移除 D42 用來確認要刪的仍是提出 Plan 時的那些檔案）與敏感檔（D14）。"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.store.models import Entry
from fileatlas.store.paths import under


def tree_digest(s: Session, e: Entry) -> str:
    """索引中 e 底下所有項目（路徑、類型，以及檔案的大小、mtime、hash）的 sha256。
    資料夾的 mtime 不列入：增減檔案已反映在項目清單裡，而有些檔案系統會自行更新它。"""
    rows = s.execute(select(Entry.rel_path, Entry.kind, Entry.size, Entry.mtime_ns, Entry.hash_xx).where(
        Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path)))
    items = sorted([p[len(e.rel_path) + 1:], k, *((size, mtime, h) if k != "dir" else ())]
                   for p, k, size, mtime, h in rows)  # 在 Python 排序：各資料庫的字串排序規則不同
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()


def sensitive_inside(s: Session, e: Entry) -> str | None:
    """索引中 e 底下的第一個敏感檔。敏感檔不能成為 Plan 的操作對象，經由上層資料夾一起動到也不行（D14）。"""
    return s.scalar(select(Entry.rel_path).where(
        Entry.target_id == e.target_id, Entry.is_sensitive, under(Entry.rel_path, e.rel_path)).limit(1))
