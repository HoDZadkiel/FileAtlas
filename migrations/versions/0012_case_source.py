"""M10 部署共通基礎：記錄大小寫設定的來源（實測值在重新同步 YAML 時保留）

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-20
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("scan_targets") as b:
        b.add_column(sa.Column("case_source", sa.String(length=10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scan_targets") as b:
        b.drop_column("case_source")
