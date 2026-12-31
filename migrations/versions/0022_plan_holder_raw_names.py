"""Executor：Plan 的持有者、改名與隔離前的原始名稱、部分 hash 的取樣大小

- plans.holder：執行中的行程；被判定中斷、由別的行程接手後，原本的行程不能再動檔案
- plan_ops.src_name_raw、quarantine_items.name_raw：NFD 或不是 UTF-8 的原始名稱，還原時才能改回原名
- entries.hash_chunk、quarantine_items.hash_chunk：改了 partial_hash_chunk_mib 之後，仍以當時的大小比對

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

COLUMNS = (
    ("plans", "holder", sa.Text()),
    ("plan_ops", "src_name_raw", sa.LargeBinary()),
    ("quarantine_items", "name_raw", sa.LargeBinary()),
    ("quarantine_items", "hash_chunk", sa.BigInteger()),
    ("entries", "hash_chunk", sa.BigInteger()),
)


def upgrade() -> None:
    for table, name, type_ in COLUMNS:  # 可為 NULL 的欄位：兩種資料庫都能直接新增，不必重建資料表
        op.add_column(table, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for table, name, _ in reversed(COLUMNS):
        op.drop_column(table, name)
