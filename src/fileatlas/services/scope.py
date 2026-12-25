"""目錄白名單（D39）：API key 在某個 target 只能看到勾選的目錄（含底下全部）。

白名單外的項目對該 key 完全不存在。為了能從根目錄往下瀏覽，白名單目錄的上層資料夾（含根目錄）仍可見，
但只當作導覽用：它們的子項只列可見的，大小與數量只計算白名單內的部分（_scope_totals）。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from sqlalchemy import false, func, or_

from fileatlas.i18n import Message
from fileatlas.services.errors import BadRequest
from fileatlas.store.paths import under


def normalize_scope_path(raw: str) -> str:
    """相對於 target 根目錄的路徑：統一斜線、去掉頭尾斜線、NFC；不能含 . 或 ..；空字串＝整個 target。"""
    parts = [p for p in raw.replace("\\", "/").split("/") if p]
    if any(p in (".", "..") for p in parts) or ":" in raw:
        raise BadRequest(Message("server.scope_path_not_relative", path=raw))
    return unicodedata.normalize("NFC", "/".join(parts))


@dataclass(frozen=True, slots=True)
class Scope:
    paths: tuple[str, ...]  # 已正規化、互不包含
    case_sensitive: bool

    @classmethod
    def build(cls, raw: list[str], case_sensitive: bool) -> Scope | None:
        """None＝不限制（白名單含根目錄，或沒有設定）。"""
        paths = sorted({normalize_scope_path(p) for p in raw})
        if not paths or "" in paths:
            return None
        key = (lambda p: p) if case_sensitive else str.lower
        kept: list[str] = []
        for p in paths:  # 去掉被其他白名單目錄包含的項目
            if not any(key(p) == key(k) or key(p).startswith(key(k) + "/") for k in kept):
                kept.append(p)
        return cls(tuple(kept), case_sensitive)

    def _k(self, s: str) -> str:
        return s if self.case_sensitive else s.lower()

    def contains(self, rel: str) -> bool:
        """rel 是白名單目錄本身或其底下的項目。"""
        r = self._k(rel)
        return any(r == self._k(p) or r.startswith(self._k(p) + "/") for p in self.paths)

    @property
    def ancestors(self) -> set[str]:
        """白名單目錄的上層資料夾（含根目錄 ""），只當導覽用。"""
        out = {""}
        for p in self.paths:
            parts = p.split("/")
            out.update("/".join(parts[:i]) for i in range(1, len(parts)))
        return out

    def is_ancestor(self, rel: str) -> bool:
        return self._k(rel) in {self._k(a) for a in self.ancestors}

    def visible(self, rel: str) -> bool:
        return self.contains(rel) or self.is_ancestor(rel)

    def sql_contains(self, col):  # noqa: ANN001, ANN201
        c = col if self.case_sensitive else func.lower(col)
        conds = []
        for p in self.paths:
            k = self._k(p)
            conds += [c == k, under(c, k)]
        return or_(*conds) if conds else false()

    def sql_visible(self, col):  # noqa: ANN001, ANN201
        c = col if self.case_sensitive else func.lower(col)
        return or_(self.sql_contains(col), c.in_([self._k(a) for a in self.ancestors]))
