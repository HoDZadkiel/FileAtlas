"""全文索引（D21）：SQLite 用 FTS5 trigram，PG 用 pg_trgm。兩者都是子字串比對，中日韓文字不需斷詞。

索引由 ensure_search_index() 在每次 `db migrate` 結束時建立或補齊（冪等），而不是寫在 migration 裡：
SQLite 的 batch migration 會重建資料表並丟掉觸發器。索引建不起來（SQLite 沒有 FTS5 trigram、
PG 沒有建立 pg_trgm 的權限）時，搜尋仍可運作，只是退回沒有索引的 LIKE。
"""

from __future__ import annotations

import logging

from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    bindparam,
    column,
    func,
    literal_column,
    select,
    table,
    text,
)
from sqlalchemy.orm import Session

from fileatlas.store.models import Entry, EntryText

log = logging.getLogger("fileatlas.search")

MIN_TRIGRAM = 3  # trigram 索引查不到少於 3 個字的字串，這時改用 LIKE
FTS = table("entry_fts", column("rowid"))

_SQLITE_TRIGGERS = [
    """CREATE TRIGGER IF NOT EXISTS entries_fts_ai AFTER INSERT ON entries BEGIN
         INSERT INTO entry_fts(rowid, name, body) VALUES (new.id, new.name, '');
       END""",
    """CREATE TRIGGER IF NOT EXISTS entries_fts_au AFTER UPDATE OF name ON entries BEGIN
         UPDATE entry_fts SET name = new.name WHERE rowid = new.id;
       END""",
    """CREATE TRIGGER IF NOT EXISTS entries_fts_ad AFTER DELETE ON entries BEGIN
         DELETE FROM entry_fts WHERE rowid = old.id;
       END""",
    """CREATE TRIGGER IF NOT EXISTS entry_text_fts_ai AFTER INSERT ON entry_text BEGIN
         UPDATE entry_fts SET body = new.text WHERE rowid = new.entry_id;
       END""",
    """CREATE TRIGGER IF NOT EXISTS entry_text_fts_au AFTER UPDATE ON entry_text BEGIN
         UPDATE entry_fts SET body = '' WHERE rowid = old.entry_id;
         UPDATE entry_fts SET body = new.text WHERE rowid = new.entry_id;
       END""",
    """CREATE TRIGGER IF NOT EXISTS entry_text_fts_ad AFTER DELETE ON entry_text BEGIN
         UPDATE entry_fts SET body = '' WHERE rowid = old.entry_id;
       END""",
]
_SQLITE_TRIGGER_NAMES = ["entries_fts_ai", "entries_fts_au", "entries_fts_ad",
                         "entry_text_fts_ai", "entry_text_fts_au", "entry_text_fts_ad"]
_PG_INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_entries_name_trgm ON entries USING gin (lower(name) gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_entry_text_trgm ON entry_text USING gin (lower(text) gin_trgm_ops)",
]


def _sqlite_fts_exists(conn: Connection) -> bool:
    return conn.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entry_fts'"
    ).first() is not None


def _populate_sqlite(conn: Connection) -> None:
    conn.exec_driver_sql("DELETE FROM entry_fts")
    conn.exec_driver_sql(
        "INSERT INTO entry_fts(rowid, name, body) "
        "SELECT e.id, e.name, COALESCE(t.text, '') FROM entries e LEFT JOIN entry_text t ON t.entry_id = e.id"
    )


def ensure_search_index(conn: Connection) -> bool:
    """建立或補齊全文索引，回傳是否可用。呼叫端負責 commit。"""
    if conn.dialect.name == "sqlite":
        created = False
        if not _sqlite_fts_exists(conn):
            try:
                with conn.begin_nested():
                    conn.exec_driver_sql("CREATE VIRTUAL TABLE entry_fts USING fts5(name, body, tokenize='trigram')")
            except Exception as exc:  # noqa: BLE001 — 舊版 SQLite 沒有 FTS5 或 trigram
                log.warning("無法建立 FTS5 trigram 索引，搜尋將退回 LIKE：%s", exc)
                return False
            created = True
        for ddl in _SQLITE_TRIGGERS:
            conn.exec_driver_sql(ddl)
        if created:
            _populate_sqlite(conn)
        return True
    if conn.dialect.name == "postgresql":
        try:
            with conn.begin_nested():
                conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
                for ddl in _PG_INDEXES:
                    conn.exec_driver_sql(ddl)
        except Exception as exc:  # noqa: BLE001 — 沒有建立擴充的權限
            log.warning("無法建立 pg_trgm 索引，搜尋仍可用但不走索引：%s", exc)
            return False
        return True
    return False


def rebuild_search_index(conn: Connection) -> bool:
    """依 entries / entry_text 重建索引內容（SQLite）；PG 的 GIN 索引由資料庫自行維護。"""
    ok = ensure_search_index(conn)
    if ok and conn.dialect.name == "sqlite":
        _populate_sqlite(conn)
    return ok


def drop_search_index(conn: Connection) -> None:
    if conn.dialect.name == "sqlite":
        for name in _SQLITE_TRIGGER_NAMES:
            conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS {name}")
        conn.exec_driver_sql("DROP TABLE IF EXISTS entry_fts")
    elif conn.dialect.name == "postgresql":
        conn.exec_driver_sql("DROP INDEX IF EXISTS ix_entry_text_trgm")
        conn.exec_driver_sql("DROP INDEX IF EXISTS ix_entries_name_trgm")


# ---- 查詢條件 ---------------------------------------------------------------


def _fts_ids(column_name: str, q: str) -> Select:
    phrase = '"' + q.replace('"', '""') + '"'
    match = literal_column("entry_fts").op("MATCH")(bindparam(None, f"{column_name} : {phrase}"))
    return select(FTS.c.rowid).where(match)


def _use_fts(s: Session, q: str) -> bool:
    if s.get_bind().dialect.name != "sqlite" or len(q) < MIN_TRIGRAM:
        return False
    return s.execute(text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entry_fts'")).first() is not None


def name_contains(s: Session, q: str) -> ColumnElement[bool]:
    """檔名包含 q（不分大小寫）。"""
    if _use_fts(s, q):
        return Entry.id.in_(_fts_ids("name", q))
    return func.lower(Entry.name).contains(q.lower(), autoescape=True)


def text_contains(s: Session, q: str) -> ColumnElement[bool]:
    """內文包含 q（不分大小寫）；沒有內文的項目不會命中。"""
    if _use_fts(s, q):
        return Entry.id.in_(_fts_ids("body", q))
    return Entry.id.in_(
        select(EntryText.entry_id).where(func.lower(EntryText.text).contains(q.lower(), autoescape=True))
    )
