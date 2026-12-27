"""網頁的一次性登入連結（D60）

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("web_sessions") as b:
        b.add_column(sa.Column("ticket", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM web_sessions WHERE ticket"))  # 舊版會把還沒用的連結當成已登入的 session
    with op.batch_alter_table("web_sessions") as b:
        b.drop_column("ticket")
