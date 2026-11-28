"""file_storage: store owner_module on resumable upload sessions (#1285).

Revision ID: c2d8f4a91e30
Revises: b1153e9c7b62 (file_storage@head on the shared trunk)
"""

import sqlalchemy as sa
from alembic import op

revision = "c2d8f4a91e30"
down_revision = "b1153e9c7b62"
branch_labels = None
depends_on = None

_TABLE = "file_storage_upload_session"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("owner_module", sa.String(128), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_column("owner_module")
