"""users: one local link per OAuth identity (#1153).

Revision ID: b1153e9c7b62
Revises: a1054e9c7b62
Create Date: 2026-11-26 07:08:21.880485
"""

from collections.abc import Sequence

from alembic import op
from users.contracts.migrations import check_unique_oauth_identities
from users.core.constants import OAUTH_IDENTITY_CONSTRAINT_NAME

# revision identifiers, used by Alembic.
revision: str = "b1153e9c7b62"
down_revision: str | None = "a1054e9c7b62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SM010 runs before SM033 on an upgrade: refuse with remediation before DDL.
    check_unique_oauth_identities(op)
    with op.batch_alter_table("users_oauth_account") as batch:
        batch.create_unique_constraint(OAUTH_IDENTITY_CONSTRAINT_NAME, ["oauth_name", "account_id"])


def downgrade() -> None:
    with op.batch_alter_table("users_oauth_account") as batch:
        batch.drop_constraint(OAUTH_IDENTITY_CONSTRAINT_NAME, type_="unique")
