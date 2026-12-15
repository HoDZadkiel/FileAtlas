"""M15a 永久移除（D42）：plan_ops 標記哪些 remove 是真正刪除

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plan_ops") as b:
        b.add_column(sa.Column("permanent", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("plan_ops") as b:
        b.drop_column("permanent")
