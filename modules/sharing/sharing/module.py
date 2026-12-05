"""Sharing module: a generic share table for resource-scoped access (GH #526)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.access.tenancy import TenantRole, tenant_role
from simple_module_core.web.audit_links import AuditLink
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from sharing.core import constants as c

if TYPE_CHECKING:
    from fastapi import FastAPI
    from simple_module_core.access.permissions import PermissionRegistry
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.web.audit_links import AuditLinkRegistry
    from simple_module_core.web.rate_limit import RateLimitRegistry


class SharingModule(ModuleBase):
    permissions = c.Permissions

    meta = ModuleMeta(
        name=c.MODULE_NAME,
        route_prefix=c.API_PREFIX,
        view_prefix=c.VIEW_PREFIX,
    )

    def register_routes(self, api_router, view_router) -> None:
        from sharing.web.endpoints.admin_api import router as admin_api
        from sharing.web.endpoints.api import router as api
        from sharing.web.endpoints.views import router as views

        api_router.include_router(api)
        api_router.include_router(admin_api)
        view_router.include_router(views)

    def register_principal_builder(self, registry) -> None:
        from sharing.contracts.subjects import get_subject_registry

        get_subject_registry(registry)

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None) -> None:
        from simple_module_core.tenant_events import TenantDeleted

        from sharing.core.tenant_cleanup import purge_tenant_data

        bus.subscribe_durable(TenantDeleted, purge_tenant_data, name=c.TENANT_CLEANUP_HANDLER)

        from simple_module_core.user_events import UserDeleted

        from sharing.core.user_cleanup import purge_user_shares

        bus.subscribe_durable(UserDeleted, purge_user_shares, name=c.USER_CLEANUP_HANDLER)

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                key="sharing.sharing",
                label=c.MENU_LABEL,
                label_key=c.MENU_LABEL_KEY,
                url=c.ADMIN_URL,
                icon=c.MENU_ICON,
                order=c.MENU_ORDER,
                section=MenuSection.ADMIN_SIDEBAR,
                group=c.MENU_GROUP,
                group_key=c.MENU_GROUP_KEY,
                permissions=[c.Permissions.VIEW],
            )
        )

    def register_permissions(self, registry: PermissionRegistry) -> None:
        super().register_permissions(registry)
        # Sharing what you own is an ordinary user action; the resource's
        # policy (``can("share")``) is what actually decides.
        registry.map_role(c.USER_ROLE, [c.Permissions.SHARE])
        for role in TenantRole:
            registry.map_role(tenant_role(role), [c.Permissions.SHARE])

    def register_rate_limits(self, registry: RateLimitRegistry) -> None:
        from simple_module_core.web.rate_limit import RateLimitRule

        registry.add_exact(
            c.CANDIDATES_URL,
            RateLimitRule(c.CANDIDATES_RATE, key="user", methods=frozenset({"GET"})),
        )

    def register_audit_links(self, registry: AuditLinkRegistry) -> None:
        from sharing.models import ResourceShare

        registry.register(
            AuditLink.for_model(
                ResourceShare,
                url_template=c.AUDIT_URL_TEMPLATE,
                label=c.AUDIT_LABEL,
                label_key=c.AUDIT_LABEL_KEY,
            )
        )
