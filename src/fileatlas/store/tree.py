"""資料夾底下內容的查詢：指紋（確認要操作的仍是提出 Plan 時的那些檔案）、檔案數、敏感檔（D14），以及依名稱找項目。"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import BigInteger, func, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql.functions import FunctionElement

from fileatlas.store.models import Entry
from fileatlas.store.paths import under


class bounded_sum(FunctionElement):  # noqa: N801 — 當成 SQL 函式使用
    """加總並限制在 bigint 之內：稀疏檔的宣告大小加起來可以超過，不能因此整個查詢失敗。"""

    type = BigInteger()
    inherit_cache = True


@compiles(bounded_sum)
def _sum_default(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    # PG 的 SUM(bigint) 回傳 numeric（Python 端是 Decimal，無法 JSON 序列化）；轉回 bigint 讓兩個後端一致。
    # 不能用 LEAST：它會略過 NULL，沒有任何資料列時會得到上限
    total = f"SUM({compiler.process(element.clauses, **kw)})"
    return f"CAST(CASE WHEN {total} > 9223372036854775807 THEN 9223372036854775807 ELSE {total} END AS BIGINT)"


@compiles(bounded_sum, "sqlite")
def _sum_sqlite(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    # SQLite 的整數 SUM 溢位時會出錯；TOTAL 以浮點加總（9 PB 以內沒有誤差），CAST 會停在上限
    return f"CAST(TOTAL({compiler.process(element.clauses, **kw)}) AS BIGINT)"


def _digests(s: Session, e: Entry) -> tuple[str, str, bool]:
    """（含 hash 的指紋, 不含 hash 的指紋, 是否每個檔案都有 hash）。指紋＝依路徑排序的 [路徑, 類型, 大小, mtime, hash]
    清單的 JSON 的 sha256。逐列計算，不把整棵子樹留在記憶體：資料夾底下可能有上百萬個項目。"""
    path = Entry.rel_path
    if s.get_bind().dialect.name == "postgresql":
        path = path.collate("C")  # 依位元組排序，與 SQLite、Python 的順序相同；預設的排序規則依語言而定
    rows = s.execute(select(Entry.rel_path, Entry.kind, Entry.size, Entry.mtime_ns, Entry.hash_xx).where(
        Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path)).order_by(path)
        .execution_options(yield_per=1000))
    full, plain, hashed, sep = hashlib.sha256(b"["), hashlib.sha256(b"["), True, ""
    for p, k, size, mtime, h in rows:
        item = [p[len(e.rel_path) + 1:], k, *(() if k == "dir" else (size, mtime))]
        plain.update((sep + json.dumps(item)).encode())
        full.update((sep + json.dumps(item if k == "dir" else [*item, h])).encode())
        hashed = hashed and (k != "file" or h is not None)
        sep = ", "
    full.update(b"]")
    plain.update(b"]")
    return full.hexdigest(), plain.hexdigest(), hashed


def tree_digest(s: Session, e: Entry) -> str:
    """索引中 e 底下所有項目（路徑、類型，以及檔案的大小、mtime、hash）的 sha256。
    資料夾的 mtime 不列入：增減檔案已反映在項目清單裡，而有些檔案系統會自行更新它。"""
    return _digests(s, e)[0]


def tree_fingerprint(s: Session, e: Entry) -> str:
    """提出 Plan 時記下的資料夾內容指紋。有檔案還沒有 hash（尚未擷取）時不計 hash：
    否則之後補上 hash，內容沒變也會被當成已變更。"""
    full, plain, hashed = _digests(s, e)
    return full if hashed else plain


def tree_matches(s: Session, e: Entry, expect: str | None) -> bool:
    """e 底下的內容仍與 tree_fingerprint 記下的相同；沒有紀錄（舊版提出的 Plan）視為不同。"""
    if not expect:
        return False
    return expect in _digests(s, e)[:2]


def tree_files(s: Session, e: Entry) -> tuple[int, int]:
    """e 底下的（檔案數, 總大小）。直接數索引：subtree_files 在掃描完成前是空的或舊的，不能用來判斷移除量。"""
    n, size = s.execute(select(func.count(), bounded_sum(Entry.size)).where(
        Entry.target_id == e.target_id, Entry.kind == "file", under(Entry.rel_path, e.rel_path))).one()
    return n, int(size or 0)


class NameLookup:
    """依路徑找索引中的項目。每個資料夾的子項只讀一次：不分大小寫的比對用不到索引，逐個操作查詢會每次掃過整張表。"""

    def __init__(self, s: Session, target_id: int, case_sensitive: bool) -> None:
        self._s, self._target_id, self._case_sensitive = s, target_id, case_sensitive
        self._children: dict[int, dict[str, list[tuple[int, str]]]] = {}

    def children(self, parent_id: int, name: str) -> list[tuple[int, str]]:
        """parent_id 底下名稱相同的項目：[(id, kind)]；不分大小寫的 target 可能不只一個。"""
        if parent_id not in self._children:
            names: dict[str, list[tuple[int, str]]] = {}
            for i, kind, n in self._s.execute(select(Entry.id, Entry.kind, Entry.name).where(
                    Entry.target_id == self._target_id, Entry.parent_id == parent_id)):
                names.setdefault(self._key(n), []).append((i, kind))
            self._children[parent_id] = names
        return self._children[parent_id].get(self._key(name), [])

    def _key(self, name: str) -> str:
        return name if self._case_sensitive else name.lower()

    def find(self, rel: str) -> list[int]:
        ids = list(self._s.scalars(select(Entry.id).where(Entry.target_id == self._target_id, Entry.rel_path == "")))
        for name in rel.split("/") if rel else ():
            ids = [i for parent in ids for i, _ in self.children(parent, name)]
        return ids


def sensitive_inside(s: Session, e: Entry) -> str | None:
    """索引中 e 底下的第一個敏感檔。敏感檔不能成為 Plan 的操作對象，經由上層資料夾一起動到也不行（D14）。"""
    return s.scalar(select(Entry.rel_path).where(
        Entry.target_id == e.target_id, Entry.is_sensitive, under(Entry.rel_path, e.rel_path)).limit(1))
