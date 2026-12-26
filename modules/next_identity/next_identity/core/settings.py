"""Module settings, DB-backed; ``SM_NEXT_IDENTITY_*`` seeds the bootstrap values."""

from __future__ import annotations

import os
from typing import ClassVar

from pydantic import Field, field_validator, model_validator
from pydantic_settings import SettingsConfigDict
from simple_module_core.settings.dotenv import env_bool, env_str
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS
from simple_module_core.settings.settings_base import DbBackedSettings
from simple_module_core.settings.stored_settings import field_error

from next_identity.core.constants import ROLE_ADMIN, ROLE_USER

_ENV_ISSUER = "SM_NEXT_IDENTITY_ISSUER"
_ENV_CLIENT_ID = "SM_NEXT_IDENTITY_CLIENT_ID"
_ENV_CLIENT_SECRET = "SM_NEXT_IDENTITY_CLIENT_SECRET"
_ENV_APP_URL = "SM_NEXT_IDENTITY_APP_URL"
_ENV_ALLOW_HTTP = "SM_NEXT_IDENTITY_ALLOW_HTTP"
_ENV_ADMIN_EMAILS = "SM_NEXT_IDENTITY_ADMIN_EMAILS"
_REQUIRED = ("issuer", "client_id", "app_url")


def normalize_email(value: str) -> str | None:
    """The form addresses are compared in, or ``None`` for one that can't be compared.

    ASCII only: Unicode folding maps distinct addresses together (``ß`` to
    ``ss``, the Kelvin sign to ``k``), and one of them may be someone else's.
    """
    address = value.strip()
    return address.lower() if address.isascii() else None


def _is_production() -> bool:
    return os.environ.get("SM_ENVIRONMENT", "development") not in NON_PROD_ENVIRONMENTS


class NextIdentitySettings(DbBackedSettings):
    """Connection to one Next-Identity Server, and who gets which role here."""

    model_config = SettingsConfigDict(extra="ignore")

    consumed_env_vars: ClassVar[frozenset[str]] = frozenset(
        {
            _ENV_ISSUER,
            _ENV_CLIENT_ID,
            _ENV_CLIENT_SECRET,
            _ENV_APP_URL,
            _ENV_ALLOW_HTTP,
            _ENV_ADMIN_EMAILS,
        }
    )

    issuer: str = env_str(_ENV_ISSUER, "")
    client_id: str = env_str(_ENV_CLIENT_ID, "")
    # Blank for a public client (PKCE only).
    client_secret: str = env_str(_ENV_CLIENT_SECRET, "")
    app_url: str = env_str(_ENV_APP_URL, "")
    allow_http: bool = env_bool(_ENV_ALLOW_HTTP)

    # The server sends no app roles. Env-seedable because the first admin can
    # only reach the Settings UI once this names them.
    admin_emails: list[str] = Field(
        default_factory=lambda: env_str(_ENV_ADMIN_EMAILS, "").split(",")
    )
    default_roles: list[str] = Field(default_factory=lambda: [ROLE_USER])

    # Bearer authentication is opt-in.
    api_audience: str = ""
    api_allowed_client_ids: list[str] = Field(default_factory=list)

    @field_validator("admin_emails", mode="after")
    @classmethod
    def _normalize_admin_emails(cls, value: list[str]) -> list[str]:
        listed = [address for address in value if address.strip()]
        normalized = [normalize_email(address) for address in listed]
        if None in normalized:
            raise ValueError("Administrator emails must be ASCII addresses")
        return list(dict.fromkeys(e for e in normalized if e))

    @field_validator("default_roles", mode="after")
    @classmethod
    def _refuse_default_admin(cls, value: list[str]) -> list[str]:
        roles = list(dict.fromkeys(r for r in (role.strip() for role in value) if r))
        if ROLE_ADMIN in roles:
            raise ValueError("Everyone who signs in gets the default roles: admin can't be one")
        return roles

    @model_validator(mode="after")
    def _check_production(self) -> NextIdentitySettings:
        if not _is_production():
            return self
        missing = [name for name in _REQUIRED if not getattr(self, name)]
        if missing:
            raise field_error(
                type(self),
                missing[0],
                "next_identity_settings_required",
                f"Next-Identity settings required in production: {', '.join(missing)}",
                value="",
                related=list(_REQUIRED),
            )
        if self.allow_http:
            raise field_error(
                type(self),
                "allow_http",
                "next_identity_http_in_production",
                "Plain http can't be allowed in production",
                value=True,
            )
        return self
