"""Tenant-role vocabulary shared by every module (#380).

A tenant membership role (``owner`` / ``admin`` / ``member``) reaches the
request principal as ``tenant:<role>`` for the *active* tenant only, so a
tenant ``admin`` can never be mistaken for the platform ``admin`` role. The
``tenants`` module assigns these; any other module maps them onto its own
permissions without depending on ``tenants``::

    from simple_module_core.access.tenancy import TenantRole, tenant_role

    registry.map_role(tenant_role(TenantRole.MEMBER), ["files.view"])
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Collection
from enum import StrEnum
from typing import Any, NamedTuple

from simple_module_core.modules.app_state import (
    get_active_tenants,
    get_services,
    get_tenant_exists,
    get_tenant_members,
    get_tenant_slug,
    get_user_tenants,
)

TENANT_ROLE_PREFIX = "tenant:"

TENANT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,49}$")
"""What a tenant id may look like: fits ``MultiTenantMixin.tenant_id``
(``VARCHAR(50)``) and is a printable identifier. Anything taken from a request
(a header, a path) must pass this before it is bound."""

DEFAULT_TENANT_ID = "default"
"""The tenant a row lands in when tenancy is not strict and none is bound.

A single-tenant install (``multi_tenant`` off) has no tenant to bind, but
``MultiTenantMixin.tenant_id`` is NOT NULL, so inserts are stamped with this.
Adoption migrations backfill existing rows with the same value. It is not the
``default_tenant`` host setting: that one *binds* a tenant per request, and
when set it replaces this constant as the fallback
(``DatabaseState.default_tenant_id``). Strict mode never uses either.
"""

PLATFORM_TENANT_ID = "platform"
"""Reserved owner of rows that belong to the install, not to any tenant.

``file_storage`` stamps platform files (branding's system logo and favicon)
with it and reads them under ``all_tenants()`` restricted to this owner. It is
distinct from :data:`DEFAULT_TENANT_ID` — the single-tenant fallback every
unbound insert lands in — so a platform lookup can never reach an ordinary
single-tenant row. :func:`is_valid_tenant_id` refuses it: no request, header,
claim, task message or ``default_tenant`` setting can bind it, and no tenant
can be created with it.
"""


def is_valid_tenant_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and value != PLATFORM_TENANT_ID
        and TENANT_ID_PATTERN.fullmatch(value) is not None
    )


class TenantIsolationError(Exception):
    """Raised when a multi-tenancy isolation constraint is violated."""


class MissingTenantError(TenantIsolationError):
    """A tenant-scoped operation ran with no tenant bound (strict mode).

    Distinct from its parent so a request handler can tell "this user has no
    organisation yet" (a user state) from a cross-tenant write (a bug or an
    attack) and answer them differently.
    """


class TenantRole(StrEnum):
    """A member's role within one tenant."""

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class TenancyMode(StrEnum):
    """Whether a host scopes requests to tenants (#418).

    ``SINGLE``: one tenant for every request: no ``TenantMiddleware``, or one
    pinned with ``fixed=``. ``MULTI``: ``multi_tenant`` is on and each request
    resolves its own.
    """

    SINGLE = "single"
    MULTI = "multi"


def request_tenant_id(request: Any) -> str | None:
    """The effective tenant for authorization and flags, without binding DB scope.

    Single-tenant hosts publish their install ID on the database state, even
    when requests stay unbound so reads can see every row. Bare apps without
    that state retain their request's tenant; multi-tenant hosts never fall back.
    """
    sm = get_services(request.app)
    if getattr(sm, "tenancy", TenancyMode.SINGLE) is TenancyMode.SINGLE:
        default = getattr(getattr(sm, "db", None), "default_tenant_id", None)
        if default:
            return default
    return getattr(request.state, "tenant_id", None)


def tenant_role(name: str) -> str:
    """The effective principal role for membership role ``name``: ``tenant:<name>``.

    Raises ``ValueError`` for a name that is not a :class:`TenantRole`, so a
    typo in a ``map_role`` call fails at boot instead of granting nothing.
    """
    try:
        role = TenantRole(name)
    except ValueError:
        raise ValueError(
            f"unknown tenant role {name!r}; expected one of {list(TenantRole)}"
        ) from None
    return f"{TENANT_ROLE_PREFIX}{role.value}"


def is_tenant_role(role: str) -> bool:
    """True for an effective tenant role (``tenant:…``) on a principal."""
    return role.startswith(TENANT_ROLE_PREFIX)


TenantExists = Callable[[str], Awaitable[bool]]
"""``async (tenant_id) -> bool``: whether a tenant with that id exists."""


async def tenant_exists(app: Any, tenant_id: str) -> bool | None:
    """Whether ``tenant_id`` names a known tenant, or ``None`` when nobody can say.

    A module that owns tenants (``tenants``) publishes ``app.state.tenant_exists``
    (a :data:`TenantExists`). Platform screens that take a tenant id from the
    URL ask through this, so they can refuse a typo without importing that
    module; with none installed the answer is ``None`` and they accept the id.
    """
    check: TenantExists | None = get_tenant_exists(app)
    if check is None:
        return None
    return bool(await check(tenant_id))


TenantSlug = Callable[[str], Awaitable[str | None]]
"""``async (tenant_id) -> slug | None``: the human-readable slug of a tenant."""


async def tenant_slug(app: Any, tenant_id: str) -> str | None:
    """The slug of ``tenant_id``, or ``None`` when unknown or no module owns tenants.

    The ``tenants`` module publishes ``app.state.tenant_slug`` (a :data:`TenantSlug`);
    clients that show or accept a slug (``/api/_meta/whoami``, the CLI's ``--tenant``)
    ask through this without importing that module.
    """
    lookup: TenantSlug | None = get_tenant_slug(app)
    return None if lookup is None else await lookup(tenant_id)


TenantMembers = Callable[[Any, str, Collection[str] | None], Awaitable[Collection[str]]]
"""``async (db, tenant_id, user_ids) -> the subset of user_ids that are members``.

``db`` is the caller's ``AsyncSession`` (typed ``Any``: core is SQLAlchemy-free),
so the lookup joins the request's unit of work instead of opening a second one.
``user_ids=None`` requests all members (for directory-side filtering)."""


async def resolve_tenant_member_ids(
    check: TenantMembers | None,
    db: Any,
    tenant_id: str,
    user_ids: Collection[str] | None,
) -> set[str] | None:
    """Apply the shared membership-reader contract for both app and worker callers."""
    if check is None:
        return None
    if user_ids is not None and not user_ids:
        return set()
    return set(await check(db, tenant_id, user_ids))


async def tenant_member_ids(
    app: Any, db: Any, tenant_id: str, user_ids: Collection[str] | None
) -> set[str] | None:
    """Which of *user_ids* belong to *tenant_id*, or ``None`` when nobody can say.

    The module that owns memberships (``tenants``) publishes
    ``app.state.tenant_members`` (a :data:`TenantMembers`). Code that must not
    reveal or act on accounts outside the active tenant (``sharing`` resolving
    a grantee) asks through this without importing that module. ``None`` means
    no membership store is installed; callers on a multi-tenant app treat it
    as "nobody" (fail closed). ``user_ids=None`` requests all members.
    """
    return await resolve_tenant_member_ids(get_tenant_members(app), db, tenant_id, user_ids)


class UserTenant(NamedTuple):
    """One active tenant membership belonging to a user."""

    id: str
    slug: str
    name: str
    role: str


UserTenants = Callable[[str], Awaitable[list[UserTenant]]]
"""``async (user_id) -> list[UserTenant]``: active tenant memberships of a user."""


async def user_tenants(app: Any, user_id: str) -> list[UserTenant] | None:
    """Active tenant memberships for *user_id*, or ``None`` when no tenants module is installed."""
    lookup: UserTenants | None = get_user_tenants(app)
    return None if lookup is None else list(await lookup(user_id))


ActiveTenants = Callable[[], Awaitable[list[str]]]
"""``async () -> list[str]``: active tenant IDs in deterministic order."""


async def active_tenants(app: Any) -> list[str] | None:
    """Active tenant IDs, or ``None`` when no tenants module is installed."""
    lookup: ActiveTenants | None = get_active_tenants(app)
    return None if lookup is None else list(await lookup())


__all__ = [
    "DEFAULT_TENANT_ID",
    "PLATFORM_TENANT_ID",
    "TENANT_ID_PATTERN",
    "TENANT_ROLE_PREFIX",
    "ActiveTenants",
    "MissingTenantError",
    "TenancyMode",
    "TenantExists",
    "TenantIsolationError",
    "TenantMembers",
    "TenantRole",
    "TenantSlug",
    "UserTenant",
    "UserTenants",
    "active_tenants",
    "is_tenant_role",
    "is_valid_tenant_id",
    "request_tenant_id",
    "resolve_tenant_member_ids",
    "tenant_exists",
    "tenant_member_ids",
    "tenant_role",
    "tenant_slug",
    "user_tenants",
]
