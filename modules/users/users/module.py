"""Users module — local-account authentication and user management."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends
from simple_module_core import AdminSurface
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.settings.module_settings import register_module_settings
from simple_module_core.web.audit_links import AuditLinkRegistry
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_core.web.setup_steps import SetupRegistry

from users.core.constants import ADMIN_ROLE_NAME, PUBLIC_PATH_PREFIXES, USER_ROLE_NAME, Permissions

if TYPE_CHECKING:
    from fastapi import FastAPI
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.eventing.invalidation import InvalidationBus
    from simple_module_core.migrations.data_compatibility import DataCompatibilityIssue

_MODULE_DEPENDENCY_AUTH = "Auth"
# Sorted after Settings for its SettingsReloaded event. Registering this
# module's settings no longer needs it: the framework owns that registry (#500).
_MODULE_DEPENDENCY_SETTINGS = "Settings"

# Menu URLs
_URL_USERS_ADMIN = "/admin/users/"
_URL_USERS_ME = "/users/me"
_URL_USERS_LOGOUT = "/users/logout"

# Menu icons
_ICON_USERS = "users"
_ICON_USER = "user"
_ICON_LOG_OUT = "log-out"


class UsersModule(ModuleBase):
    permissions = Permissions

    meta = ModuleMeta(
        name="Users",
        provides_auth=True,
        route_prefix="/api/users",
        view_prefix="/users",
        # Sign-in and self-service stay on /users; the management CRUD
        # belongs with the other admin screens. One view_prefix cannot
        # express both, hence the second router.
        admin=AdminSurface(
            prefix="/admin/users",
            routes="users.admin.views:router",
            menu_group="Access",
            menu_group_key="ui.nav_groups.access",
        ),
        depends_on=[_MODULE_DEPENDENCY_AUTH],
        optional_depends_on=[_MODULE_DEPENDENCY_SETTINGS],
    )

    def register_principal_builder(self, registry) -> None:
        from users.core.directory import UsersDirectory

        registry.directory = UsersDirectory()

    def doctor_diagnostics(self, database_url: str):
        from users.core.diagnostics import account_email_diagnostics

        return account_email_diagnostics(database_url, self.meta.name)

    def register_settings(self, app: FastAPI) -> None:
        from users.core.settings import UsersSettings
        from users.core.state import UsersState
        from users.core.token_secrets import RuntimeTokenSecrets

        token_secrets = RuntimeTokenSecrets(
            lambda: (
                getattr(app.state, "sm", None).settings.secret_key
                if getattr(app.state, "sm", None) is not None
                else app.state.boot_settings.secret_key
            )
        )
        register_module_settings(
            app,
            "users",
            UsersSettings,
            lambda s: UsersState(settings=s, token_secrets=token_secrets),
        )

        from users.accounts.provider import UsersAuthProvider

        app.state.auth.auth_provider = UsersAuthProvider()

        # Other modules read accounts through the directory, never
        # ``users.models`` (GH #501).
        from simple_module_core.access.role_directory import set_role_directory
        from simple_module_core.access.user_directory import set_user_directory

        from users.core.directory import UsersDirectory

        directory = UsersDirectory()
        set_user_directory(app, directory)
        set_role_directory(app, directory)

        # The public shell renders a "Sign up" link only when signup is open —
        # /users/register 404s otherwise. Registered here (not in the view
        # layer) so it is set before the first request is served.
        from simple_module_hosting.frontend.shared_props import register_inertia_shared_provider

        from users.web.shared_props import users_shared_props

        register_inertia_shared_provider(app, users_shared_props)

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None) -> None:
        """Rebuild the OAuth client cache when the users settings reload.

        Routes mount at construction (before DB hydration), so the cache is the
        single source of truth at request time. Rebuilding it here lets an admin
        add/remove a provider via the settings UI without a restart.
        """
        if app is None:
            return

        import importlib

        settings_reloaded = importlib.import_module("settings.contracts.events").SettingsReloaded
        from users.core.startup import _build_oauth_clients

        async def _rebuild_oauth_clients(event: settings_reloaded) -> None:
            if event.package != "users":
                return
            _build_oauth_clients(app)
            # Same reason: turning demo mode on from the settings UI has to
            # seed the accounts and refresh the cached ids, or the buttons
            # appear on a sign-in page that 404s until the next restart.
            from users.demo import ensure_demo_users

            await ensure_demo_users(app)

        bus.subscribe(settings_reloaded, _rebuild_oauth_clients)

    def register_invalidations(self, bus: InvalidationBus, app: FastAPI) -> None:
        """Let another worker's revocation drop this worker's cached counter.

        ``_version_still_current`` runs on nearly every authenticated request, so
        the stored ``session_version`` is cached per process. Without this the
        cache is the reason a password change made because an account is
        believed compromised leaves the *other* workers admitting the old
        sessions for the rest of their TTL (GH #318).
        """
        from users.accounts.session_revocation import subscribe
        from users.admin import summary_cache
        from users.core import roles_cache

        subscribe(bus)
        # The admin user screens' cached role list: the setup wizard can add
        # the admin role after every worker cached the seeded ``user`` role.
        roles_cache.subscribe(bus, app)
        summary_cache.subscribe(bus, app)

    def register_exception_handlers(self, app: FastAPI) -> None:
        from users.core.errors import install_exception_handlers

        install_exception_handlers(app)

    def register_middleware(self, app: FastAPI) -> None:
        """Guard demo sessions early and resolved demo identities after auth."""
        from simple_module_hosting import add_middleware

        from users.demo.guard import (
            DemoReadOnlyMiddleware,
            DemoWritePredicateMiddleware,
            demo_principal_refusal,
        )

        app.state.users.demo_write_allowlist.has_predicate_middleware = True
        app.state.auth.principal_guards.append(demo_principal_refusal)
        app.add_middleware(DemoReadOnlyMiddleware)
        add_middleware(app, DemoWritePredicateMiddleware, stage="after_rate_limit")

    def register_public_routes(self, registry: PublicRouteRegistry) -> None:
        for prefix in PUBLIC_PATH_PREFIXES:
            registry.add_prefix(prefix)

    def register_permissions(self, registry: PermissionRegistry) -> None:
        super().register_permissions(registry)
        registry.map_role(USER_ROLE_NAME, [Permissions.SELF_PROFILE])

    def register_setup_steps(self, registry: SetupRegistry) -> None:
        """Gate the app until a local account exists — see ``users.core.setup``."""
        from users.core.setup import build_admin_step

        registry.add(build_admin_step())

    def register_audit_links(self, registry: AuditLinkRegistry) -> None:
        # Built in users.core.audit: the link now carries a batch resolver that
        # names each row (full_name, or the email while an invite is
        # outstanding), which is a query and does not belong in a hook file.
        from users.core.audit import build_user_audit_link, linked_user_audit_links

        registry.register(build_user_audit_link(_URL_USERS_ADMIN))
        for link in linked_user_audit_links():
            registry.register(link)

    def register_menu_items(self, registry: MenuRegistry) -> None:
        # Admin-only user management
        registry.add(
            MenuItem(
                label="Users",
                label_key="users.nav.users",
                url=_URL_USERS_ADMIN,
                icon=_ICON_USERS,
                order=100,
                roles=[ADMIN_ROLE_NAME],
            )
        )
        # Self-service: profile + logout live in the user dropdown.
        registry.add(
            MenuItem(
                label="Profile",
                label_key="users.nav.profile",
                url=_URL_USERS_ME,
                icon=_ICON_USER,
                order=990,
                section=MenuSection.USER_DROPDOWN,
            )
        )
        registry.add(
            MenuItem(
                label="Logout",
                label_key="users.nav.logout",
                url=_URL_USERS_LOGOUT,
                icon=_ICON_LOG_OUT,
                order=999,
                section=MenuSection.USER_DROPDOWN,
                method="post",
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from users.admin.api import admin_router
        from users.auth_local import api as auth_local_api
        from users.auth_local.browser_guard import require_browser_csrf
        from users.auth_local.token_api import router as token_router
        from users.auth_local.views import router as auth_views
        from users.contracts.schemas import UserCreate, UserRead
        from users.demo.api import router as demo_router
        from users.oauth.api import register_oauth_routes
        from users.web.deps import fastapi_users

        api_router.include_router(auth_local_api.router)
        api_router.include_router(demo_router, dependencies=[Depends(require_browser_csrf)])
        # Bearer-token routes set no cookie and touch no session, so a
        # cross-origin client (CORS SPA, mobile) needs no session CSRF token.
        api_router.include_router(token_router)
        api_router.include_router(admin_router)
        csrf = Depends(require_browser_csrf)
        throughput = Depends(auth_local_api.enforce_auth_throughput_limit)
        # Throughput-wrap the stock fastapi-users routers; ``require_signup_enabled``
        # gates /register at request time so ``allow_signup`` is hot-reloadable.
        api_router.include_router(
            fastapi_users.get_reset_password_router(),
            prefix="/auth",
            tags=["users-auth"],
            dependencies=[csrf, throughput],
        )
        api_router.include_router(
            fastapi_users.get_verify_router(UserRead),  # ty: ignore[invalid-argument-type]
            prefix="/auth",
            tags=["users-auth"],
            dependencies=[csrf, throughput],
        )
        api_router.include_router(
            fastapi_users.get_register_router(UserRead, UserCreate),  # ty: ignore[invalid-argument-type]
            prefix="/auth",
            tags=["users-auth"],
            dependencies=[
                csrf,
                Depends(auth_local_api.require_signup_enabled),
                throughput,
            ],
        )
        register_oauth_routes(api_router)

        view_router.include_router(auth_views)

    async def check_data_compatibility(self, db: Any) -> list[DataCompatibilityIssue]:
        from users.core.data_compatibility import check_data_compatibility

        return await check_data_compatibility(db)

    async def on_startup(self, app: FastAPI) -> None:
        """Build the mailer, limiters, OAuth clients and the seeded admin.

        The body lives in ``users.core.startup``: every step reads a DB-hydrated
        setting, so it must run after the lifespan's hydration, and keeping it
        out of this file keeps that boundary visible.
        """
        from users.core.startup import run_startup

        await run_startup(self, app)
