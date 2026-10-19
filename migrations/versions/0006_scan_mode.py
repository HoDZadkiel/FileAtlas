"""scan_runs.mode：增量 / 全量掃描

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-19
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("scan_runs") as batch_op:
        batch_op.add_column(
            sa.Column("mode", sa.String(length=12), nullable=False, server_default="incremental")
        )


def downgrade() -> None:
    with op.batch_alter_table("scan_runs") as batch_op:
        batch_op.drop_column("mode")
