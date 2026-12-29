"""PostgreSQL：路徑的唯一索引改用 sha256，另加 hash 索引供依路徑查詢

btree 索引每列約 2.7 KB，很長的路徑寫不進去，會讓整次掃描失敗。唯一性改由路徑的 sha256 保證；
`rel_path = …` 與 `IN (…)` 的查詢改用 hash 索引（只存 32 位元雜湊，沒有長度限制），查詢不必改寫。
SQLite 沒有這個限制，維持原狀。

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # text 不能直接轉 bytea（convert_to 不是 immutable，不能用在索引）：反斜線先重複一次，轉換後就是原本的位元組
    op.execute(sa.text(r"CREATE UNIQUE INDEX uq_entries_target_path_sha ON entries "
                       r"(target_id, sha256(replace(rel_path, '\', '\\')::bytea))"))
    op.execute(sa.text("CREATE INDEX ix_entries_path_hash ON entries USING hash (rel_path)"))
    op.drop_constraint("uq_entries_target_path", "entries", type_="unique")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # 舊的索引放不下的項目先移除（底下的子項路徑更長，會一起移除）；磁碟上的檔案不受影響
    op.execute(sa.text("DELETE FROM entries WHERE octet_length(rel_path) > 2600"))
    op.create_unique_constraint("uq_entries_target_path", "entries", ["target_id", "rel_path"])
    op.drop_index("ix_entries_path_hash", table_name="entries")
    op.drop_index("uq_entries_target_path_sha", table_name="entries")
