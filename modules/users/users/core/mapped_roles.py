"""Role rows for the roles modules name in ``PermissionRegistry.map_role``."""

from __future__ import annotations

import logging

from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.access.tenancy import is_tenant_role
from simple_module_db import suppress_audit
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from users.core.constants import ADMIN_ROLE_NAME, USER_ROLE_NAME
from users.models import Role

logger = logging.getLogger(__name__)

_SEEDED_ELSEWHERE = {ADMIN_ROLE_NAME, USER_ROLE_NAME}
_NAME_MAX_LENGTH = 64
_DESCRIPTION = "Defined by a module"


async def ensure_mapped_roles(db: AsyncSession, registry: PermissionRegistry) -> list[str]:
    """Create the missing row of every role a module maps; return the new names.

    Without a row a mapped role cannot be assigned to anyone. Tenant roles come
    from memberships, never from this table, and ``admin`` / ``user`` have their
    own seeding rules. Existing rows are left alone.
    """
    # Any casing of "tenant:": the Role model refuses them all, which would stop the boot.
    names = {r for r in registry.code_roles if not is_tenant_role(r.casefold())}
    names -= _SEEDED_ELSEWHERE
    if too_long := sorted(n for n in names if len(n) > _NAME_MAX_LENGTH):
        logger.warning("Role names over %d characters skipped: %s", _NAME_MAX_LENGTH, too_long)
        names.difference_update(too_long)
    if not names:
        return []
    existing = set((await db.execute(select(Role.name).where(Role.name.in_(names)))).scalars())
    missing = sorted(names - existing)
    await db.flush()  # suppression below must only cover these rows
    with suppress_audit(db):
        db.add_all(Role(name=name, description=_DESCRIPTION) for name in missing)
        await db.flush()
    return missing
