"""plans、plan_ops

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "plans",
        sa.Column("id", PK, nullable=False),
        sa.Column("target_id", PK, nullable=False),
        sa.Column("api_key_id", sa.BigInteger(), nullable=True),
        sa.Column("caller", sa.String(length=100), nullable=True),
        sa.Column("mode_at_submit", sa.String(length=10), nullable=False),
        sa.Column("display_at_submit", sa.String(length=10), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(length=100), nullable=True),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["target_id"], ["scan_targets.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("plans") as batch_op:
        batch_op.create_index(batch_op.f("ix_plans_api_key_id"), ["api_key_id"], unique=False)
        batch_op.create_index("ix_plans_target_status", ["target_id", "status"], unique=False)

    op.create_table(
        "plan_ops",
        sa.Column("id", PK, nullable=False),
        sa.Column("plan_id", PK, nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("op", sa.String(length=8), nullable=False),
        sa.Column("entry_id", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("src_rel_path", sa.Text(), nullable=True),
        sa.Column("dst_rel_path", sa.Text(), nullable=True),
        sa.Column("rename_template", sa.String(length=255), nullable=True),
        sa.Column("expect_size", sa.BigInteger(), nullable=True),
        sa.Column("expect_mtime_ns", sa.BigInteger(), nullable=True),
        sa.Column("expect_hash", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["plan_id"], ["plans.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("plan_ops") as batch_op:
        batch_op.create_index(batch_op.f("ix_plan_ops_plan_id"), ["plan_id"], unique=False)


def downgrade() -> None:
    op.drop_table("plan_ops")
    op.drop_table("plans")
