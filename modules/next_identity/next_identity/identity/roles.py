"""App roles, decided here on every request: the auth server sends none."""

from __future__ import annotations

from typing import TYPE_CHECKING

from auth.oidc_common.tenant import without_tenant_roles

from next_identity.core.constants import ROLE_ADMIN
from next_identity.core.settings import normalize_email

if TYPE_CHECKING:
    from next_identity.core.settings import NextIdentitySettings

_warned: set[str] = set()


def roles_for(
    settings: NextIdentitySettings, *, email: str | None, email_verified: bool
) -> list[str]:
    """The default roles, plus admin for a listed address the server verified.

    An unverified address proves nothing: anyone could register an admin's.
    """
    roles = without_tenant_roles(
        list(settings.default_roles), warned=_warned, provider="NextIdentity"
    )
    address = normalize_email(email) if email else None
    if address and email_verified and address in settings.admin_emails:
        roles.append(ROLE_ADMIN)
    return roles


def known_roles(settings: NextIdentitySettings) -> dict[str, str]:
    """Role names the permission editor lists."""
    return {role: role for role in (ROLE_ADMIN, *settings.default_roles)}
