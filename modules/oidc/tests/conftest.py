"""Build an OIDC-selected app; mock only the external identity provider."""

import json

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from oidc.core.settings import OidcSettings
from oidc_flow_helpers import _AUDIENCE, _KID, _PRIVATE_KEY
from simple_module_core.modules.discovery import discover_modules
from simple_module_db.models.base import all_module_bases
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.boot.migrations import resolve_head_revisions
from simple_module_hosting.config.settings import Settings
from sqlalchemy import text


@pytest.fixture
async def oidc_app(httpx_mock, request):
    # Explicitly boot without Settings UI or Users-dependent modules.
    modules = [
        m.meta.name
        for m in discover_modules()
        if m.meta.name not in {"Users", "Settings", "Keycloak"}
        and "Users" not in m.meta.depends_on
        and "Settings" not in m.meta.depends_on
    ]
    app = create_app(
        Settings(
            database_url="sqlite+aiosqlite:///:memory:",
            environment="testing",
            secret_key="test-secret-key",
            multi_tenant=False,
            auth_provider="oidc",
            modules_enabled=modules,
        )
    )
    async with app.state.sm.db.engine.begin() as conn:

        def create(sync):
            for base in all_module_bases:
                if "oidc_user_cache" not in base.metadata.tables:
                    base.metadata.create_all(sync)

        await conn.run_sync(create)
        from alembic.config import Config
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from alembic.script import ScriptDirectory

        revision = ScriptDirectory.from_config(Config("host/alembic.ini")).get_revision("oidc@head")

        def migrate(sync):
            with Operations.context(MigrationContext.configure(sync)):
                revision.module.upgrade()

        await conn.run_sync(migrate)
        await conn.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        )
        for head in resolve_head_revisions():
            await conn.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": head})

    # Settings hydration restores defaults; supply DB-backed values before startup.
    config = {
        "provider": "entra",
        "tenant_id": "test-tenant",
        "client_id": _AUDIENCE,
        "client_secret": "secret",
        "api_audience": "api",
        "role_mapping": {"admin": "admin", "user": "user"},
    }
    config.update(getattr(request, "param", {}))
    oidc_settings = OidcSettings(**config)
    issuer = oidc_settings.discovery_url.split("/.well-known/", 1)[0]
    if oidc_settings.provider == "generic":
        endpoint_base = f"{issuer}/protocol/openid-connect"
        authorization_url = f"{endpoint_base}/auth"
        keys_url = f"{endpoint_base}/certs"
    else:
        endpoint_base = "https://idp"
        authorization_url = f"{endpoint_base}/authorize"
        keys_url = "https://idp/keys"
    from simple_module_db.queries.stored_settings import Setting

    async with app.state.sm.db.session_factory() as db:
        for name, value in oidc_settings.model_dump().items():
            db.add(Setting(key=f"oidc.{name}", value=json.dumps(value), value_type="json"))
        await db.commit()

    httpx_mock.add_response(
        url=oidc_settings.discovery_url,
        json={
            "issuer": issuer,
            "authorization_endpoint": authorization_url,
            "token_endpoint": f"{endpoint_base}/token",
            "jwks_uri": keys_url,
            "end_session_endpoint": f"{endpoint_base}/logout",
        },
        is_reusable=True,
    )
    jwk = json.loads(RSAAlgorithm.to_jwk(_PRIVATE_KEY.public_key()))
    jwk.update(kid=_KID, use="sig")
    httpx_mock.add_response(url=keys_url, json={"keys": [jwk]}, is_reusable=True, is_optional=True)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def flow_client(oidc_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=oidc_app), base_url="http://testserver"
    ) as client:
        yield client


@pytest.fixture
def rsa_keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()
