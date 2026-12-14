"""M15a 目錄白名單（D39）：API key 可限定每個 target 內可見的目錄

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("api_keys") as b:
        b.add_column(sa.Column("scope", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("api_keys") as b:
        b.drop_column("scope")
