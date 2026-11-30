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


async def test_logout_destination_handles_starlette_host_and_mount_routes():
    from httpx import ASGITransport, AsyncClient
    from starlette.routing import Host, Mount, Router

    app = FastAPI()
    app.state.host = SimpleNamespace(settings=HostSettings())
    app.router.routes.insert(0, Host("other.example", app=Router()))

    # Does not crash with KeyError('headers') even when scope is omitted.
    assert logout_redirect_url(app) == "/users/login"

    # Outer GET / is shadowed when the matching Host router has no root route.
    @app.get("/")
    async def root():
        return {"ok": True}

    matched_scope = {"type": "http", "headers": [(b"host", b"other.example")]}
    assert logout_redirect_url(app, scope=matched_scope) == "/users/login"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://other.example") as c:
        assert (await c.get("/")).status_code == 404

    # Non-matching host still resolves to the outer GET /.
    other_scope = {"type": "http", "headers": [(b"host", b"app.test")]}
    assert logout_redirect_url(app, scope=other_scope) == "/"

    # A root Mount whose child router has no root route also returns 404 -> /users/login.
    mount_app = FastAPI()
    mount_app.state.host = SimpleNamespace(settings=HostSettings())
    mount_app.router.routes.append(Mount("/", app=Router()))
    assert logout_redirect_url(mount_app) == "/users/login"
    async with AsyncClient(transport=ASGITransport(app=mount_app), base_url="http://test") as c:
        assert (await c.get("/")).status_code == 404

    # A StaticFiles(html=False) mount at / returns 404 for GET / -> /users/login.
    from starlette.staticfiles import StaticFiles

    static_app = FastAPI()
    static_app.state.host = SimpleNamespace(settings=HostSettings())
    static_app.mount("/", StaticFiles(directory=".", html=False))
    assert logout_redirect_url(static_app) == "/users/login"
    async with AsyncClient(transport=ASGITransport(app=static_app), base_url="http://test") as c:
        assert (await c.get("/")).status_code == 404


async def test_logout_destination_detects_real_frontend_and_respects_partial_match(tmp_path):
    from httpx import ASGITransport, AsyncClient

    (tmp_path / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    app = FastAPI()
    app.state.host = SimpleNamespace(settings=HostSettings())
    app.frontend("/", directory=str(tmp_path))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/")).status_code == 200
    assert logout_redirect_url(app) == "/"

    # A POST / route produces Match.PARTIAL for GET / -> 405, shadowing the frontend.
    @app.post("/")
    async def post_root():
        return {"ok": True}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/")).status_code == 405
    assert logout_redirect_url(app) == "/users/login"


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
