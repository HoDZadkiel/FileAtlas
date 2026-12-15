"""M12 網路檔案系統（D35）：每次 run 記錄 target 所在的檔案系統類型與是否為網路檔案系統

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-13
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("scan_runs") as b:
        b.add_column(sa.Column("fs_type", sa.String(length=32), nullable=True))
        b.add_column(sa.Column("fs_network", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scan_runs") as b:
        b.drop_column("fs_network")
        b.drop_column("fs_type")
