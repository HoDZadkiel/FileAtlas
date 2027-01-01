"""PostgreSQL：依資料夾查詢底下項目用的索引

0021 移除路徑的 btree 索引後，「某個資料夾底下」的查詢只能讀完整個 target；計畫的每個資料夾操作都要查好幾次。
索引只存路徑的前 200 個字元，不受 btree 每列大小的限制（store/paths.py 的 PREFIX_CHARS）。
SQLite 以路徑的唯一索引查詢，不需要。

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(sa.text('CREATE INDEX ix_entries_path_prefix ON entries '
                       '(target_id, "left"(rel_path, 200) text_pattern_ops)'))


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_index("ix_entries_path_prefix", table_name="entries")
