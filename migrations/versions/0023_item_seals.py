"""Executor：搬動前記下的參考值（executor/seal.py），復原、還原與 undo 時用來確認仍是同一個項目

舊的紀錄為 NULL：沒有參考值可以比對，還原時要由使用者在 CLI 確認。

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

COLUMNS = (
    ("plan_ops", "seal"),
    ("plan_ops", "replace_seal"),
    ("quarantine_items", "seal"),
)


def upgrade() -> None:
    for table, name in COLUMNS:  # 可為 NULL 的欄位：兩種資料庫都能直接新增，不必重建資料表
        op.add_column(table, sa.Column(name, sa.JSON(), nullable=True))


def downgrade() -> None:
    for table, name in reversed(COLUMNS):
        op.drop_column(table, name)
