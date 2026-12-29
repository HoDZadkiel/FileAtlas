"""路徑欄位的查詢條件。"""

from __future__ import annotations

from sqlalchemy import Boolean, func
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement


class _between_names(FunctionElement):  # noqa: N801 — SQL 函式的寫法
    """SQLite 專用的範圍條件（low <= col < high），讓查詢只讀索引中的那一段；其他資料庫的排序規則不同，恆為真。"""

    type = Boolean()
    inherit_cache = True

    def self_group(self, against=None):  # noqa: ANN001, ANN202
        return self  # 預設會寫成 (…) = 1，SQLite 就不會用索引


@compiles(_between_names)
def _any_db(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    return "(1 = 1)"


@compiles(_between_names, "sqlite")
def _sqlite(element, compiler, **kw):  # noqa: ANN001, ANN003, ANN202
    col, low, high = (compiler.process(c, **kw) for c in element.clauses)
    return f"({col} >= {low} AND {col} < {high})"


def under(col, base: str):  # noqa: ANN001, ANN201
    """col 在 base 資料夾底下（不含 base 本身），區分大小寫。

    SQLite 的 LIKE 對英文字母不分大小寫，只用 startswith 會把 Docs/ 當成 docs/ 底下；再比對一次原字串才準確。
    LIKE 保留給 PostgreSQL 使用索引。"""
    prefix = base + "/"
    return (_between_names(col, prefix, base + "0")  # "0" 是 "/" 的下一個字元
            & col.startswith(prefix, autoescape=True) & (func.substr(col, 1, len(prefix)) == prefix))
