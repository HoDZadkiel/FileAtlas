"""路徑欄位的查詢條件。"""

from __future__ import annotations

from sqlalchemy import func


def under(col, base: str):  # noqa: ANN001, ANN201
    """col 在 base 資料夾底下（不含 base 本身），區分大小寫。

    SQLite 的 LIKE 對英文字母不分大小寫，只用 startswith 會把 Docs/ 當成 docs/ 底下；再比對一次原字串才準確。
    LIKE 保留給 PostgreSQL 使用索引。"""
    prefix = base + "/"
    return col.startswith(prefix, autoescape=True) & (func.substr(col, 1, len(prefix)) == prefix)
