"""entries 的 parent_id 索引改為 parent_id 在前

原本的 (target_id, parent_id) 只有同時指定 target_id 才用得到：「找某個資料夾的子項」與刪除 entries 時的
外鍵檢查都會掃過整張表，大量搬移或刪除的時間因此隨索引大小成倍增加。

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-16
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_entries_parent_target", "entries", ["parent_id", "target_id"])
    op.drop_index("ix_entries_target_parent", table_name="entries")


def downgrade() -> None:
    op.create_index("ix_entries_target_parent", "entries", ["target_id", "parent_id"])
    op.drop_index("ix_entries_parent_target", table_name="entries")
