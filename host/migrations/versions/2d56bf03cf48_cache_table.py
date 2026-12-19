"""cache table (GH #1458)

Framework-owned ``sm_cache`` for the database cache store. Its own root and
``cache`` label: it depends on no module's tables.

Revision ID: 2d56bf03cf48
Revises:
Create Date: 2026-12-19 09:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2d56bf03cf48"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = ("cache",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sm_cache",
        sa.Column("key", sa.String(length=512), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stale_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("written_at", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_sm_cache")),
    )
    op.create_index(op.f("ix_sm_cache_expires_at"), "sm_cache", ["expires_at"], unique=False)
    op.create_index(op.f("ix_sm_cache_stale_until"), "sm_cache", ["stale_until"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_sm_cache_stale_until"), table_name="sm_cache")
    op.drop_index(op.f("ix_sm_cache_expires_at"), table_name="sm_cache")
    op.drop_table("sm_cache")
