"""Permissions module definition."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.audit_links import AuditLink, AuditLinkRegistry
from simple_module_core.web.menu import MenuItem, MenuSection
from simple_module_db import independent_session, suppress_audit

from permissions.core.constants import (
    _MODULE_AUTH,
    _MODULE_USERS,
    USER_CLEANUP_HANDLER,
    Permissions,
)

if TYPE_CHECKING:
    from fastapi import FastAPI
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.eventing.invalidation import InvalidationBus
    from sqlalchemy.ext.asyncio import AsyncSession


async def _resolve_role_permission_labels(_db: AsyncSession, ids: list[str]) -> dict[str, str]:
    """Render a composite primary key as "admin · settings.create".

    ``RolePermission`` is keyed on ``(role_name, permission_key)``, and the
    audit trail records a composite key as ``str(tuple)`` — so the cell was
    rendering a Python tuple repr, quotes and all. Both halves are already in
    the id, so this needs no query: it parses the repr the recorder wrote and
    joins it the way the rest of the product writes the pair.
    """
    labels: dict[str, str] = {}
    for raw in ids:
        try:
            parsed = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            continue
        if isinstance(parsed, tuple) and all(isinstance(part, str) for part in parsed):
            labels[raw] = " · ".join(parsed)
    return labels


class PermissionsModule(ModuleBase):
    permissions = Permissions

    def register_principal_builder(self, registry) -> None:
        from permissions.grants.principal import role_overlays

        registry.role_overlays = role_overlays

    meta = ModuleMeta(
        name="Permissions",
        route_prefix="/api/permissions",
        view_prefix="/admin/permissions",
        depends_on=[_MODULE_AUTH],
        optional_depends_on=[_MODULE_USERS],
        i18n_audience="admin",
    )

    def register_menu_items(self, registry) -> None:
        from permissions.core.constants import Permissions

        registry.add(
            MenuItem(
                key="permissions.permissions",
                label="Permissions",
                label_key="permissions.browse.title",
                url="/admin/permissions/",
                icon="shield-check",
                section=MenuSection.ADMIN_SIDEBAR,
                group="access",
                group_key="ui.nav_groups.access",
                permissions=[Permissions.MANAGE],
            )
        )

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None) -> None:
        from simple_module_core.user_events import UserDeleted

        from permissions.grants.user_cleanup import purge_user_grants

        bus.subscribe_durable(UserDeleted, purge_user_grants, name=USER_CLEANUP_HANDLER)

    def register_audit_links(self, registry: AuditLinkRegistry) -> None:
        """Name role-grant rows, and tag them with their table.

        No ``url_template``: a role/permission pair is a join row with no
        screen of its own — the role editor edits the whole role at once — so
        the audit cell renders the pair unlinked.
        """
        from permissions.models import RolePermission

        registry.register(
            AuditLink.for_model(
                RolePermission,
                url_template="",
                label="Role permission",
                label_key="permissions.audit.role_permission",
                label_resolver=_resolve_role_permission_labels,
            )
        )
        registry.attach_url_template("Role", "/admin/permissions/roles/{id}/edit")

    def register_permissions(self, registry: PermissionRegistry) -> None:
        from permissions.grants.principal import direct_grants_for
        from permissions.grants.source import direct_grant_source

        super().register_permissions(registry)
        # Direct per-user grants join the framework's one resolution, so every
        # module's RequiresPermission, the menu and the frontend honour them.
        registry.add_grant_source(direct_grant_source, session_source=direct_grants_for)

    def register_invalidations(self, bus: InvalidationBus, app: FastAPI) -> None:
        """Let another worker's grant change drop this worker's cached grants."""
        from permissions.grants.source import subscribe

        subscribe(bus, app)
        from permissions.grants.role_invalidation import subscribe as subscribe_roles

        self._refresh = subscribe_roles(bus, app)

    async def on_startup(self, app: FastAPI) -> None:
        """Replay persisted role→permission rows into the live registry."""
        from permissions.core.service import PermissionService

        registry = app.state.sm.permissions
        async with independent_session(app) as db:
            service = PermissionService(db, registry)
            await service.load_all_into_registry()
            with suppress_audit(db):
                await service.sync_admin_all_permissions()

        if hasattr(self, "_refresh"):
            self._refresh.start()

    async def on_shutdown(self, app: FastAPI) -> None:
        if hasattr(self, "_refresh"):
            await self._refresh.stop()
