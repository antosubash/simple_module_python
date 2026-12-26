"""Signed-in users and their server-side sessions."""

from __future__ import annotations

import uuid as uuid_mod
from datetime import datetime
from typing import ClassVar

from simple_module_db.models.base import create_module_base
from simple_module_db.models.types import AwareDateTime
from sqlalchemy import BigInteger, Text, UniqueConstraint
from sqlmodel import Field

Base = create_module_base("next_identity")


class NextIdentityUser(Base, table=True):  # ty: ignore[unsupported-base]
    """Maps an auth-server subject to a stable framework UUID."""

    __tablename__ = "next_identity_user"
    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_next_identity_user_issuer_subject"),
    )
    __tenant_scope__: ClassVar[str] = "global"

    id: uuid_mod.UUID = Field(default_factory=uuid_mod.uuid4, primary_key=True)
    issuer: str
    subject: str
    email: str = ""
    full_name: str | None = None
    last_login_at: datetime | None = Field(default=None, sa_type=AwareDateTime())


class NextIdentitySession(Base, table=True):  # ty: ignore[unsupported-base]
    """One entry of the SDK's session store. ``value`` is encrypted by the SDK."""

    __tablename__ = "next_identity_session"
    __tenant_scope__: ClassVar[str] = "global"
    __audit_exclude__: ClassVar[bool] = True

    # sha256 of the SDK's key, which holds the session id or the user's subject.
    key: str = Field(primary_key=True, max_length=64)
    value: str = Field(sa_type=Text)
    # BIGINT: a 32-bit Unix time overflows in 2038.
    expires_at: int = Field(sa_type=BigInteger, index=True)
