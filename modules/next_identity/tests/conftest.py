"""Build an app that signs in through a stand-in Next-Identity Server."""

import json
import re

import httpx
import pytest
from next_identity_server import API_AUDIENCE, APP_URL, CLIENT_ID, ISSUER, NextIdentityServer
from simple_module_core.modules.discovery import discover_modules
from simple_module_db.models.base import all_module_bases
from simple_module_db.queries.stored_settings import Setting
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.boot.migrations import resolve_head_revisions
from simple_module_hosting.config.settings import Settings
from sqlalchemy import text


@pytest.fixture
def server(httpx_mock) -> NextIdentityServer:
    fake = NextIdentityServer()
    httpx_mock.add_callback(
        fake.answer, url=re.compile(re.escape(ISSUER)), is_reusable=True, is_optional=True
    )
    return fake


@pytest.fixture
async def identity_app(server, request):
    modules = [
        m.meta.name
        for m in discover_modules()
        if m.meta.name not in {"Users", "Settings"}
        and not {"Users", "Settings"} & set(m.meta.depends_on)
    ]
    app = create_app(
        Settings(
            database_url="sqlite+aiosqlite:///:memory:",
            environment="testing",
            secret_key="test-secret-key",
            multi_tenant=False,
            auth_provider="NextIdentity",
            modules_enabled=modules,
        )
    )
    async with app.state.sm.db.engine.begin() as conn:
        for base in all_module_bases:
            await conn.run_sync(base.metadata.create_all)
        await conn.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        )
        for head in resolve_head_revisions():
            await conn.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": head})
    stored = {
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": "secret",
        "app_url": APP_URL,
        "admin_emails": ["Alice@Example.com"],
        "api_audience": API_AUDIENCE,
        **getattr(request, "param", {}),
    }
    async with app.state.sm.db.session_factory() as db:
        for name, value in stored.items():
            db.add(Setting(key=f"next_identity.{name}", value=json.dumps(value), value_type="json"))
        await db.commit()
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def visitor(identity_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=identity_app), base_url=APP_URL
    ) as client:
        yield client


@pytest.fixture
def sign_in(visitor, server):
    """Sign in through the whole redirect chain; returns the callback's response."""

    async def run() -> httpx.Response:
        started = await visitor.get("/api/next_identity/auth/login")
        assert started.status_code == 302, started.text
        return await visitor.get(server.authorize(started.headers["location"]))

    return run


@pytest.fixture
def whoami(visitor):
    """The authenticated principal, or None."""

    async def run(**headers: str) -> dict | None:
        response = await visitor.get("/api/_meta/whoami", headers=headers)
        if response.status_code == 401:
            return None
        assert response.status_code == 200, response.text
        return response.json()

    return run
