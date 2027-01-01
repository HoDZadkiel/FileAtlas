"""路徑欄位的查詢條件。"""

from __future__ import annotations

from sqlalchemy import Boolean, func
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement


PREFIX_CHARS = 200  # PostgreSQL 的路徑索引只存前幾個字元：btree 每列約 2.7 KB，放不下很長的路徑（migration 0024）


class _between_names(FunctionElement):  # noqa: N801 — SQL 函式的寫法
    """範圍條件（low <= col < high），讓查詢只讀索引中的那一段。兩種資料庫能用的索引不同，只是縮小範圍，
    準確的比對在 under()。參數：col、low、high，以及 low 與 high 的前 PREFIX_CHARS 個字元。"""

    type = Boolean()
    inherit_cache = True

    def self_group(self, against=None):  # noqa: ANN001, ANN202
        return self  # 預設會寫成 (…) = 1，SQLite 就不會用索引


@compiles(_between_names)
def _any_db(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    return "(1 = 1)"


@compiles(_between_names, "postgresql")
def _postgresql(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    # ~>=~、~<=~ 依位元組比較，不受資料庫的排序規則影響，也是 text_pattern_ops 索引能用的運算子。
    # 上限用 <=：超過 PREFIX_CHARS 時 low 與 high 的前段相同
    col, _, _, low, high = (compiler.process(c, **kw) for c in element.clauses)
    head = f'"left"({col}, {PREFIX_CHARS})'
    return f"({head} ~>=~ {low} AND {head} ~<=~ {high})"


@compiles(_between_names, "sqlite")
def _sqlite(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    col, low, high, _, _ = (compiler.process(c, **kw) for c in element.clauses)
    return f"({col} >= {low} AND {col} < {high})"


def under(col, base: str):  # noqa: ANN001, ANN201
    """col 在 base 資料夾底下（不含 base 本身），區分大小寫。

    SQLite 的 LIKE 對英文字母不分大小寫，只用 startswith 會把 Docs/ 當成 docs/ 底下；再比對一次原字串才準確。"""
    prefix, end = base + "/", base + "0"  # "0" 是 "/" 的下一個字元
    return (_between_names(col, prefix, end, prefix[:PREFIX_CHARS], end[:PREFIX_CHARS])
            & col.startswith(prefix, autoescape=True) & (func.substr(col, 1, len(prefix)) == prefix))
