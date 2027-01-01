"""還沒讀內容的檔案（D63）用的索引

查詢結果要說明有沒有檔案還沒讀內容，worker 每次輪詢也要看；沒有索引的話，每次都會讀完整個 target。
只包含待讀的檔案，所以大多數時候是空的。

Revision ID: 0025
Revises: 0024
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pending = sa.text("extract_sig = 'pending'")
    op.create_index("ix_entries_pending", "entries", ["target_id", "last_changed_run_id", "id"],
                    sqlite_where=pending, postgresql_where=pending)


def downgrade() -> None:
    op.drop_index("ix_entries_pending", table_name="entries")
