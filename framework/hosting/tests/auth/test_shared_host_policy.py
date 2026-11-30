"""Shared account-link and authentication policy (#971, #975)."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from simple_module_hosting.auth.auth_policy import login_redirect_url, logout_redirect_url
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_hosting.pipeline.public_urls import public_origin


def test_public_origin_prefers_module_then_host():
    host = HostSettings(public_base_url="https://host.example/")
    assert public_origin(host, "https://module.example/") == "https://module.example"
    assert public_origin(host) == "https://host.example"
    assert public_origin(HostSettings()) == ""


@pytest.mark.parametrize("provider", ["Users", "Keycloak", "Oidc"])
def test_login_destination_uses_host_and_falls_back_without_dashboard(provider):
    app = FastAPI()
    app.state.host = SimpleNamespace(settings=HostSettings())
    app.state.sm = SimpleNamespace(
        modules=(), view_prefixes={provider: "/auth", "Home": "", "Other": "/o"}
    )
    assert login_redirect_url(app, provider) == "/"
    app.state.sm.view_prefixes = {provider: "/auth", "Other": "/o"}
    assert login_redirect_url(app, provider) == "/"
    app.state.host.settings = HostSettings(login_redirect_url="/custom/")
    assert login_redirect_url(app, provider) == "/custom/"


@pytest.mark.parametrize("value", ["", "   "])
def test_host_normalizes_blank_login_destination(value):
    assert HostSettings(login_redirect_url=value).login_redirect_url == "/dashboard/"


def test_host_preserves_valid_login_destination():
    assert HostSettings(login_redirect_url="/home/").login_redirect_url == "/home/"


def test_logout_destination_falls_back_to_login_without_root_route():
    app = FastAPI()
    app.state.host = SimpleNamespace(settings=HostSettings())
    assert logout_redirect_url(app) == "/users/login"

    app.state.host.settings = HostSettings(logout_redirect_url="/goodbye")
    assert logout_redirect_url(app) == "/goodbye"

    app.state.host.settings = HostSettings()

    @app.get("/")
    async def root():
        return {"ok": True}

    assert logout_redirect_url(app) == "/"


def test_logout_destination_handles_starlette_host_routes():
    from starlette.routing import Host, Router

    host_router = Router()
    app = FastAPI()
    app.state.host = SimpleNamespace(settings=HostSettings())
    app.router.routes.insert(0, Host("other.example", app=host_router))

    # Does not crash with KeyError('headers') even when scope is omitted.
    assert logout_redirect_url(app) == "/users/login"

    # Matching Host router without a root route still falls back to login.
    scope = {"type": "http", "headers": [(b"host", b"other.example")]}
    assert logout_redirect_url(app, scope=scope) == "/users/login"

    # When a root route exists after the Host route, non-matching hosts still find it.
    @app.get("/")
    async def root():
        return {"ok": True}

    assert (
        logout_redirect_url(app, scope={"type": "http", "headers": [(b"host", b"app.test")]}) == "/"
    )


def test_logout_destination_detects_low_priority_frontend_route():
    from starlette.routing import Match

    app = FastAPI()
    app.state.host = SimpleNamespace(settings=HostSettings())
    app.router._match_low_priority = lambda scope: (  # type: ignore[attr-defined]
        (Match.FULL, scope) if scope.get("path") == "/" else (Match.NONE, {})
    )
    assert logout_redirect_url(app) == "/"


@pytest.mark.parametrize(
    "package,removed",
    [
        (
            "users",
            [
                "cookie_secure",
                "login_redirect_url",
                "bootstrap_email",
                "bootstrap_password",
                "bootstrap_user_email",
                "bootstrap_user_password",
            ],
        ),
        ("keycloak", ["admin_role", "login_redirect_url"]),
        ("oidc", ["login_redirect_url"]),
        ("background_tasks", ["max_retries"]),
    ],
)
def test_removed_rows_are_ignored_before_parsing(package, removed, caplog):
    from background_tasks.core.settings import BackgroundTasksSettings
    from keycloak.core.settings import KeycloakSettings
    from oidc.core.settings import OidcSettings
    from simple_module_core.settings.settings_hydrate import build_settings
    from users.core.settings import UsersSettings

    cls = {
        "users": UsersSettings,
        "keycloak": KeycloakSettings,
        "oidc": OidcSettings,
        "background_tasks": BackgroundTasksSettings,
    }[package]
    cfg = build_settings(cls, dict.fromkeys(removed, ("invalid legacy value", "int")))
    assert all(not hasattr(cfg, name) for name in removed)
    assert not caplog.records
