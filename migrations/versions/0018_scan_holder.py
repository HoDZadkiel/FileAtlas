"""掃描的持有者與心跳：行程中斷後能判斷 running 的 run 已沒有人在執行，立即釋放 target

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("scan_runs") as b:
        b.add_column(sa.Column("holder", sa.Text(), nullable=True))
        b.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scan_runs") as b:
        b.drop_column("heartbeat_at")
        b.drop_column("holder")
