"""OAuth account table — links a (provider, account_id) pair to a User row.

Column surface mirrors fastapi-users' ``SQLAlchemyBaseOAuthAccountTableUUID``
so ``SQLAlchemyUserDatabase`` binds to it without inheriting from the upstream
base class (whose ``Mapped[...]`` columns are incompatible with SQLModel's
metaclass — same constraint as ``User`` / ``UserAccessToken``).
"""

# NOTE: intentionally no ``from __future__ import annotations`` — SQLModel
# Relationship resolution requires runtime annotations.

import uuid
from datetime import datetime
from typing import Any, ClassVar

import sqlalchemy as sa
from fastapi_users_db_sqlalchemy.generics import GUID
from simple_module_db.models.types import AwareDateTime
from sqlmodel import Field

from users.core.constants import OAUTH_IDENTITY_CONSTRAINT_NAME
from users.models._base import Base


class OAuthAccount(Base, table=True):  # ty: ignore[unsupported-base]
    """One row per (provider, account_id) link to a local User."""

    __audit_redact_fields__: ClassVar[set[str]] = {"refresh_token", "access_token"}

    __tablename__ = "users_oauth_account"
    __table_args__ = (
        sa.UniqueConstraint(
            "oauth_name", "issuer", "account_id", name=OAUTH_IDENTITY_CONSTRAINT_NAME
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_type=GUID,
        primary_key=True,
    )
    user_id: uuid.UUID = Field(
        sa_type=GUID,
        foreign_key="users_user.id",
        ondelete="CASCADE",
        index=True,
    )
    oauth_name: str = Field(max_length=100, index=True)
    # Issuer URL for OIDC providers (empty string for non-OIDC providers or
    # unscoped legacy links) so switching discovery URLs never collides on sub (#1222).
    issuer: str = Field(
        default="",
        max_length=512,
        index=True,
        sa_column_kwargs={"server_default": ""},
    )
    access_token: str = Field(sa_type=sa.Text)
    expires_at: int | None = Field(default=None)
    refresh_token: str | None = Field(default=None, sa_type=sa.Text)
    account_id: str = Field(max_length=320, index=True)
    account_email: str | None = Field(default=None, max_length=320)
    # The IdP's profile, refreshed on every sign-in (#877): who the identity is
    # at the provider, for administrators and for a provider that changes its key.
    subject: str | None = Field(default=None, max_length=320)
    username: str | None = Field(default=None, max_length=320)
    display_name: str | None = Field(default=None, max_length=320)
    extra: dict[str, Any] | None = Field(default=None, sa_type=sa.JSON)
    last_sign_in_at: datetime | None = Field(default=None, sa_type=AwareDateTime())
