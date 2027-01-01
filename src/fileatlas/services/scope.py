"""目錄白名單（D39）：API key 在某個 target 只能看到勾選的目錄（含底下全部）。

白名單外的項目對該 key 完全不存在。為了能從根目錄往下瀏覽，白名單目錄的上層資料夾（含根目錄）仍可見，
但只當作導覽用：它們的子項只列可見的，大小與數量只計算白名單內的部分（_scope_totals）。

比對一律區分大小寫：不分大小寫的 target 先由 resolve_paths 換成索引中的寫法。資料庫與 Python 轉小寫的規則不同，
而且這種 target 也可能同時有只差大小寫的兩個資料夾，只勾選其中一個就不能看到另一個。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from fileatlas.i18n import Message
from fileatlas.services.errors import BadRequest
from fileatlas.store.models import Entry
from fileatlas.store.paths import under


def normalize_scope_path(raw: str) -> str:
    """相對於 target 根目錄的路徑：統一斜線、去掉頭尾斜線、NFC；不能含 . 或 ..；空字串＝整個 target。"""
    parts = [p for p in raw.replace("\\", "/").split("/") if p]
    if any(p in (".", "..") for p in parts) or ":" in raw:
        raise BadRequest(Message("server.scope_path_not_relative", path=raw))
    return unicodedata.normalize("NFC", "/".join(parts))


def stored_scope_path(s: Session, target_id: int | None, raw: str) -> str:
    """要存進白名單的路徑。反斜線在 Linux、macOS 上可以是名稱的一部分：索引中有完全相同的項目就照原樣，否則當成分隔字元。"""
    literal = unicodedata.normalize("NFC", "/".join(p for p in raw.split("/") if p))
    if "\\" in literal and s.scalar(select(Entry.id).where(
            Entry.target_id == target_id, Entry.rel_path == literal)) is not None:
        return literal
    return normalize_scope_path(raw)


def resolve_paths(s: Session, target_id: int, paths: list[str]) -> list[str]:
    """不分大小寫的 target：白名單的路徑換成索引中的寫法。有完全相同的就用它；否則逐層找只差大小寫的，
    有好幾個時無法判斷是哪一個，就都不算（保留原樣，不會符合任何項目）。"""
    exact = set(s.scalars(select(Entry.rel_path).where(Entry.target_id == target_id, Entry.rel_path.in_(paths))))
    return [p if p in exact else _find(s, target_id, p) for p in paths]


def _find(s: Session, target_id: int, path: str) -> str:
    parent = s.scalar(select(Entry.id).where(Entry.target_id == target_id, Entry.rel_path == ""))
    done: list[str] = []
    rest = path.split("/")
    while rest:
        same = {name: i for i, name in s.execute(select(Entry.id, Entry.name).where(
            Entry.target_id == target_id, Entry.parent_id == parent)) if name.lower() == rest[0].lower()}
        name = rest[0] if rest[0] in same else next(iter(same)) if len(same) == 1 else None
        if name is None:
            break
        parent = same[name]
        done.append(name)
        rest.pop(0)
    return "/".join([*done, *rest])


@dataclass(frozen=True, slots=True)
class Scope:
    paths: tuple[str, ...]  # 已正規化、互不包含

    @classmethod
    def build(cls, raw: list[str]) -> Scope | None:
        """raw 是 stored_scope_path 存下的路徑。None＝不限制（白名單含根目錄，或沒有設定）。"""
        paths = sorted(set(raw))
        if not paths or "" in paths:
            return None
        kept: list[str] = []
        for p in paths:  # 去掉被其他白名單目錄包含的項目
            if not any(p.startswith(k + "/") for k in kept):
                kept.append(p)
        return cls(tuple(kept))

    def contains(self, rel: str) -> bool:
        """rel 是白名單目錄本身或其底下的項目。"""
        return any(rel == p or rel.startswith(p + "/") for p in self.paths)

    @property
    def ancestors(self) -> set[str]:
        """白名單目錄的上層資料夾（含根目錄 ""），只當導覽用。"""
        out = {""}
        for p in self.paths:
            parts = p.split("/")
            out.update("/".join(parts[:i]) for i in range(1, len(parts)))
        return out

    def is_ancestor(self, rel: str) -> bool:
        return rel in self.ancestors

    def visible(self, rel: str) -> bool:
        return self.contains(rel) or self.is_ancestor(rel)

    def sql_contains(self, col):  # noqa: ANN001, ANN201
        return or_(false(), *(cond for p in self.paths for cond in (col == p, under(col, p))))

    def sql_visible(self, col):  # noqa: ANN001, ANN201
        return or_(self.sql_contains(col), col.in_(self.ancestors))
