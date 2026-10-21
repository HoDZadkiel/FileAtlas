"""entries 的 (target_id, device, inode) 索引：掃描時以 inode 預先配對搬移，沿用擷取結果

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-21
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_entries_target_inode", "entries", ["target_id", "device", "inode"])


def downgrade() -> None:
    op.drop_index("ix_entries_target_inode", table_name="entries")
