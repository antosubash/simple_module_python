"""Module declaration, provider selection and boot."""

import pytest
from auth.contracts.provider import AuthProvider
from next_identity.core.settings import NextIdentitySettings
from next_identity.core.state import NextIdentityState
from next_identity.identity.provider import NextIdentityAuthProvider
from next_identity.module import NextIdentityModule
from oidc.module import OidcModule
from simple_module_core.modules.discovery import select_auth_provider
from simple_module_core.web.public_routes import PublicRouteRegistry
from users.module import UsersModule


def test_provider_satisfies_the_protocol():
    provider = NextIdentityAuthProvider(NextIdentityState(settings=NextIdentitySettings()))
    assert isinstance(provider, AuthProvider)
    assert provider.get_login_url(None) == "/next-identity/login"


@pytest.mark.parametrize(
    ("preferred", "kept"), [("users", "Users"), ("nextidentity", "NextIdentity")]
)
def test_only_the_selected_provider_stays(preferred, kept):
    installed = [UsersModule(), OidcModule(), NextIdentityModule()]
    assert [m.meta.name for m in select_auth_provider(installed, preferred)] == [kept]


def test_public_routes_are_method_specific():
    registry = PublicRouteRegistry()
    NextIdentityModule().register_public_routes(registry)
    assert registry.matches("GET", "/api/next_identity/auth/callback")
    assert registry.matches("POST", "/api/next_identity/auth/backchannel-logout")
    assert not registry.matches("GET", "/api/next_identity/auth/backchannel-logout")
    assert not registry.matches("GET", "/api/next_identity/anything")


async def test_production_boot_refuses_wrong_settings(identity_app, monkeypatch):
    state = identity_app.state.next_identity
    state.settings = state.settings.model_copy(update={"app_url": "not a url"})
    monkeypatch.setattr(identity_app.state.sm.settings, "environment", "production")
    with pytest.raises(RuntimeError, match="misconfigured"):
        await NextIdentityModule().on_startup(identity_app)


async def test_unconfigured_sign_in_answers_503(identity_app, visitor):
    state = identity_app.state.next_identity
    state.settings = state.settings.model_copy(update={"issuer": ""})
    assert (await visitor.get("/api/next_identity/auth/login")).status_code == 503
