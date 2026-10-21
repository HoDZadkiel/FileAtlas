"""變更歷史保留（D10）：清除超過 target `history_days` 的 entry_history。只動索引，不碰檔案。"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from fileatlas.store.models import EntryHistory, utcnow

PRUNE_BATCH = 5000  # 分批刪除並逐批 commit，避免長時間鎖住資料庫


def history_cutoff(days: int, now: datetime | None = None) -> datetime | None:
    """早於這個時間的歷史可以清除；days 為 0（永久保留）時回傳 None。"""
    return None if days <= 0 else (now or utcnow()) - timedelta(days=days)


def count_prunable(s: Session, target_id: int, days: int, now: datetime | None = None) -> int:
    cutoff = history_cutoff(days, now)
    if cutoff is None:
        return 0
    return s.scalar(select(func.count()).select_from(EntryHistory).where(
        EntryHistory.target_id == target_id, EntryHistory.changed_at < cutoff)) or 0


def prune_history(s: Session, target_id: int, days: int, now: datetime | None = None,
                  batch: int = PRUNE_BATCH) -> int:
    """刪除該 target 早於保留期限的歷史，回傳刪除筆數。每批都會 commit。"""
    cutoff = history_cutoff(days, now)
    if cutoff is None:
        return 0
    total = 0
    while True:
        ids = list(s.scalars(select(EntryHistory.id).where(
            EntryHistory.target_id == target_id, EntryHistory.changed_at < cutoff).limit(batch)))
        if not ids:
            return total
        s.execute(delete(EntryHistory).where(EntryHistory.id.in_(ids)))
        s.commit()
        total += len(ids)
