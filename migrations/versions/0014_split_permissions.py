"""M15a 權限細分（D38）：API key 與 Plan 的操作模式拆成 rename 與 remove 兩項，依原模式換算

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

# observe＝全關、organize＝rename、full＝rename＋安全移除；既有資料換算後行為不變
RENAME = "CASE WHEN {col} IN ('organize', 'full') THEN 1 ELSE 0 END"
REMOVE = "CASE WHEN {col} = 'full' THEN 'safe' ELSE 'none' END"


def upgrade() -> None:
    for table, mode, rename, remove in (("api_keys", "op_mode", "can_rename", "remove_level"),
                                        ("plans", "mode_at_submit", "rename_at_submit", "remove_at_submit")):
        with op.batch_alter_table(table) as b:
            b.add_column(sa.Column(rename, sa.Boolean(), nullable=True))
            b.add_column(sa.Column(remove, sa.String(length=10), nullable=True))
        op.execute(f"UPDATE {table} SET {rename} = ({RENAME.format(col=mode)}) = 1, "
                   f"{remove} = {REMOVE.format(col=mode)}")
        with op.batch_alter_table(table) as b:
            b.alter_column(rename, existing_type=sa.Boolean(), nullable=False)
            b.alter_column(remove, existing_type=sa.String(length=10), nullable=False)


def downgrade() -> None:
    for table, rename, remove in (("api_keys", "can_rename", "remove_level"),
                                  ("plans", "rename_at_submit", "remove_at_submit")):
        with op.batch_alter_table(table) as b:
            b.drop_column(remove)
            b.drop_column(rename)
