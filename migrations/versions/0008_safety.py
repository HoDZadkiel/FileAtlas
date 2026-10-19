"""M7 安全強化：中斷復原、hash 驗證、目的地取代、操作紀錄

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-19
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plan_ops") as b:
        b.add_column(sa.Column("replace_entry_id", sa.BigInteger(), nullable=True))
        b.add_column(sa.Column("replace_size", sa.BigInteger(), nullable=True))
        b.add_column(sa.Column("replace_mtime_ns", sa.BigInteger(), nullable=True))
        b.add_column(sa.Column("replace_hash", sa.String(length=64), nullable=True))
        b.add_column(sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("plans") as b:
        b.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("quarantine_items") as b:
        b.add_column(sa.Column("hash", sa.String(length=64), nullable=True))
        b.add_column(sa.Column("hash_partial", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("reason", sa.String(length=8), nullable=False, server_default="remove"))


def downgrade() -> None:
    with op.batch_alter_table("quarantine_items") as b:
        b.drop_column("reason")
        b.drop_column("hash_partial")
        b.drop_column("hash")
    with op.batch_alter_table("plans") as b:
        b.drop_column("heartbeat_at")
    with op.batch_alter_table("plan_ops") as b:
        for c in ("undone_at", "executed_at", "replace_hash", "replace_mtime_ns", "replace_size", "replace_entry_id"):
            b.drop_column(c)
