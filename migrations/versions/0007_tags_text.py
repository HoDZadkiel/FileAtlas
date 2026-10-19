"""entry_tags、entry_text（M6a）

全文索引（SQLite FTS5 / PG pg_trgm）不在這裡建立，而是由 store/search.py 的 ensure_search_index()
在每次 `db migrate` 結束時建立或補齊：SQLite 的 batch 模式會重建資料表並丟掉觸發器，放在 migration 裡
之後任何改動 entries 的 migration 都可能讓索引失效。

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-19
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "entry_tags",
        sa.Column("entry_id", ID, nullable=False),
        sa.Column("tag", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.ForeignKeyConstraint(["entry_id"], ["entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("entry_id", "tag", "source"),
    )
    op.create_index("ix_entry_tags_tag", "entry_tags", ["tag"])
    op.create_table(
        "entry_text",
        sa.Column("entry_id", ID, nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("chars", sa.Integer(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["entry_id"], ["entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("entry_id"),
    )


def downgrade() -> None:
    from fileatlas.store.search import drop_search_index

    drop_search_index(op.get_bind())
    op.drop_table("entry_text")
    op.drop_index("ix_entry_tags_tag", table_name="entry_tags")
    op.drop_table("entry_tags")
