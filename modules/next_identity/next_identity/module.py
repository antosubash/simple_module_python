"""Next-Identity Server as the app's sign-in, through the nextidp SDK."""

from __future__ import annotations

from typing import TYPE_CHECKING

from simple_module_core.access.role_directory import MappedRoleDirectory, set_role_directory
from simple_module_core.access.user_directory import set_user_directory
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS
from simple_module_core.settings.module_settings import register_module_settings
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from next_identity.core.constants import (
    _MODULE_AUTH,
    _MODULE_SETTINGS,
    AUTH_BACKCHANNEL_LOGOUT_PATH,
    AUTH_CALLBACK_PATH,
    AUTH_LOGIN_PATH,
    BACKCHANNEL_LOGOUT_RATE,
    LOGGED_OUT_PATH,
    LOGIN_PATH,
    LOGOUT_PATH,
    PROVIDER_NAME,
)

if TYPE_CHECKING:
    from fastapi import FastAPI


class NextIdentityModule(ModuleBase):
    # SM_AUTH_PROVIDER matches this name: ``NextIdentity``, not the package's.
    meta = ModuleMeta(
        name="NextIdentity",
        provides_auth=True,
        route_prefix="/api/next_identity",
        view_prefix="/next-identity",
        depends_on=[_MODULE_AUTH],
        optional_depends_on=[_MODULE_SETTINGS],
    )

    def register_principal_builder(self, registry) -> None:
        from next_identity.identity.directory import NextIdentityDirectory

        registry.directory = NextIdentityDirectory()

    def register_settings(self, app: FastAPI) -> None:
        from next_identity.core.settings import NextIdentitySettings
        from next_identity.core.state import NextIdentityState
        from next_identity.identity.directory import NextIdentityDirectory
        from next_identity.identity.provider import NextIdentityAuthProvider
        from next_identity.identity.roles import known_roles

        register_module_settings(
            app, PROVIDER_NAME, NextIdentitySettings, lambda s: NextIdentityState(settings=s)
        )
        state = app.state.next_identity
        set_user_directory(app, NextIdentityDirectory())
        set_role_directory(app, MappedRoleDirectory(lambda: known_roles(state.settings)))
        app.state.auth.auth_provider = NextIdentityAuthProvider(state)

    def register_middleware(self, app: FastAPI) -> None:
        from next_identity.web.middleware import SessionCookieMiddleware

        # ``depends_on`` Auth makes this the outer of the two.
        app.add_middleware(SessionCookieMiddleware)

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                label="Logout",
                label_key="next_identity.nav.logout",
                url=LOGOUT_PATH,
                icon="log-out",
                order=999,
                section=MenuSection.USER_DROPDOWN,
                method="post",
            )
        )

    def register_public_routes(self, registry) -> None:
        for path in (LOGIN_PATH, LOGGED_OUT_PATH, AUTH_LOGIN_PATH, AUTH_CALLBACK_PATH):
            registry.add_exact(path, methods={"GET"})
        registry.add_exact(LOGOUT_PATH, methods={"POST"})
        registry.add_exact(
            AUTH_BACKCHANNEL_LOGOUT_PATH, methods={"POST"}, rate=BACKCHANNEL_LOGOUT_RATE
        )

    async def on_startup(self, app: FastAPI) -> None:
        # The auth server itself isn't contacted: an outage there must not stop
        # a deploy. Wrong settings do.
        configured = app.state.next_identity.sign_in(app) is not None
        if not configured and app.state.sm.settings.environment not in NON_PROD_ENVIRONMENTS:
            raise RuntimeError("Next-Identity sign-in is misconfigured; the log says why")

    async def on_shutdown(self, app: FastAPI) -> None:
        await app.state.next_identity.aclose()
