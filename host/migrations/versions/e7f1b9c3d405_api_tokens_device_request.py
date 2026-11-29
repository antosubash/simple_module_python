"""api_tokens: add device authorization request table (GH #1179)

Stores pending and completed RFC 8628 device authorization requests for CLI
browser login. ``device_code_hash`` and ``user_code_hash`` hold SHA-256 hex
digests; ``sealed_token`` holds a Fernet-encrypted PAT cleared on first poll.

Revision ID: e7f1b9c3d405
Revises: d3e9a5b7c124
Create Date: 2026-11-28 22:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from fastapi_users_db_sqlalchemy.generics import GUID

# revision identifiers, used by Alembic.
revision: str = "e7f1b9c3d405"
down_revision: str | None = "d3e9a5b7c124"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "api_tokens_device_request",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("device_code_hash", sa.String(length=64), nullable=False),
        sa.Column("user_code_hash", sa.String(length=64), nullable=False),
        sa.Column("client_name", sa.String(length=100), nullable=False),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("tenant_hint", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("user_id", GUID(), nullable=True),
        sa.Column("tenant_id", sa.String(length=50), nullable=True),
        sa.Column("token_id", sa.Uuid(), nullable=True),
        sa.Column("sealed_token", sa.Text(), nullable=True),
        sa.Column("failed_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_tokens_device_request")),
    )
    op.create_index(
        "ix_api_tokens_device_request_device_code_hash",
        "api_tokens_device_request",
        ["device_code_hash"],
        unique=True,
    )
    op.create_index(
        "ix_api_tokens_device_request_user_code_hash",
        "api_tokens_device_request",
        ["user_code_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_api_tokens_device_request_user_id"),
        "api_tokens_device_request",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_api_tokens_device_request_expires_at"),
        "api_tokens_device_request",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_api_tokens_device_request_expires_at"), table_name="api_tokens_device_request"
    )
    op.drop_index(
        op.f("ix_api_tokens_device_request_user_id"), table_name="api_tokens_device_request"
    )
    op.drop_index(
        "ix_api_tokens_device_request_user_code_hash", table_name="api_tokens_device_request"
    )
    op.drop_index(
        "ix_api_tokens_device_request_device_code_hash", table_name="api_tokens_device_request"
    )
    op.drop_table("api_tokens_device_request")
