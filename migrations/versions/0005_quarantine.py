"""quarantine_items

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "quarantine_items",
        sa.Column("id", PK, nullable=False),
        sa.Column("target_id", PK, nullable=False),
        sa.Column("plan_id", sa.BigInteger(), nullable=False),
        sa.Column("plan_op_id", sa.BigInteger(), nullable=False),
        sa.Column("entry_id", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("original_rel_path", sa.Text(), nullable=False),
        sa.Column("quarantine_rel_path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["target_id"], ["scan_targets.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("quarantine_items") as batch_op:
        batch_op.create_index(batch_op.f("ix_quarantine_items_plan_id"), ["plan_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_quarantine_items_target_id"), ["target_id"], unique=False)


def downgrade() -> None:
    op.drop_table("quarantine_items")
