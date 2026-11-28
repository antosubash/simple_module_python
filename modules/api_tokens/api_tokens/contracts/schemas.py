"""SQLModel DTOs for the api_tokens module — its public surface."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import ConfigDict, field_validator
from sqlmodel import Field, SQLModel

from api_tokens.core.constants import (
    DEVICE_CLIENT_NAME_MAX,
    DEVICE_HOSTNAME_MAX,
    DEVICE_TENANT_HINT_MAX,
    MAX_SCOPES,
    NAME_MAX_LENGTH,
)


class TokenView(SQLModel):
    """A token as lists show it. Never carries the secret or its hash."""

    model_config = ConfigDict(from_attributes=True)  # ty: ignore[invalid-assignment]

    id: uuid.UUID
    kind: str
    name: str
    prefix: str
    scopes: list[str]
    roles: list[str] = []
    owner_user_id: uuid.UUID | None = None
    owner_email: str | None = None
    tenant_id: str | None = None
    created_at: datetime | None = None
    created_by: str | None = None
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class CreatedToken(SQLModel):
    """The one response that carries the plaintext token."""

    token: str
    item: TokenView


class _CreateBase(SQLModel):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    scopes: list[str] = Field(min_length=1, max_length=MAX_SCOPES)
    # Bounded above by the ``max_lifetime_days`` setting, checked in the service.
    expires_in_days: int = Field(ge=1)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped


class PersonalTokenCreate(_CreateBase):
    """Create a personal access token for the signed-in user."""


class ServiceKeyCreate(_CreateBase):
    """Create a service key. ``roles`` may not include ``admin``."""

    roles: list[str] = Field(default_factory=list, max_length=50)


class RevokedCount(SQLModel):
    """How many tokens a bulk revoke ended."""

    revoked: int


def _strip_required(value: str, field_name: str) -> str:
    if "\x00" in value:
        raise ValueError(f"{field_name} must not contain NUL bytes")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be blank")
    return stripped


class DeviceStartRequest(SQLModel):
    """Initiate an RFC 8628 device authorization flow for a CLI."""

    client_name: str = Field(min_length=1, max_length=DEVICE_CLIENT_NAME_MAX)
    hostname: str = Field(min_length=1, max_length=DEVICE_HOSTNAME_MAX)
    tenant: str | None = Field(default=None, max_length=DEVICE_TENANT_HINT_MAX)

    @field_validator("client_name")
    @classmethod
    def _strip_client(cls, value: str) -> str:
        return _strip_required(value, "client_name")

    @field_validator("hostname")
    @classmethod
    def _strip_host(cls, value: str) -> str:
        return _strip_required(value, "hostname")

    @field_validator("tenant")
    @classmethod
    def _strip_tenant(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "\x00" in value:
            raise ValueError("tenant must not contain NUL bytes")
        stripped = value.strip()
        return stripped or None


class DeviceStartResponse(SQLModel):
    """Response from ``POST /api/api_tokens/device/start``."""

    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


class DeviceTokenRequest(SQLModel):
    """Poll ``POST /api/api_tokens/device/token`` for an approved token."""

    device_code: str = Field(min_length=1, max_length=256)


class DeviceTokenResponse(SQLModel):
    """One-time token delivery from ``POST /api/api_tokens/device/token``."""

    access_token: str
    token_type: str = "bearer"
    expires_at: datetime | None = None
    tenant_id: str | None = None
    tenant_slug: str | None = None


class DeviceApproveRequest(SQLModel):
    """Browser submission approving a pending device authorization request."""

    user_code: str = Field(min_length=1, max_length=32)
    request_id: uuid.UUID | None = None
    tenant_id: str | None = Field(default=None, max_length=50)
    scopes: list[str] = Field(min_length=1, max_length=MAX_SCOPES)
    expires_in_days: int = Field(ge=1)


class DeviceDenyRequest(SQLModel):
    """Browser submission denying a pending device authorization request."""

    user_code: str = Field(min_length=1, max_length=32)
    request_id: uuid.UUID | None = None
