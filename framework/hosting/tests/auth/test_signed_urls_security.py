"""Tests for signed-URL token_guard, SM031, OpenAPI, origins, and log scrubbing (#1349)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from simple_module_core.runtime.signed_urls import SignedUrlVerification, sign_temporary_url
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.auth.signed_urls import (
    RequiresSignedUrl,
    build_signed_url,
    build_temporary_signed_url,
)
from simple_module_hosting.auth.token_guard import (
    GATE_SIGNED_URL,
    TokenAllowed,
    dependant_gate_kinds,
    route_admits_tokens,
    token_route_guard,
)
from simple_module_hosting.boot._openapi import (
    SESSION_SCHEME,
    SIGNED_URL_SCHEME,
    install_openapi_filter,
)
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_hosting.observability._observability import RequestLoggingMiddleware
from simple_module_hosting.observability.sentry_scrub_text import REDACTED, scrub_text
from simple_module_hosting.pipeline._route_access import check_unguarded_api_routes

SECRET_1 = "hosting-secret-primary-0123456789"


@dataclass
class _Principal:
    id: str = "u1"
    roles: list[str] = field(default_factory=lambda: ["user"])
    permissions: list[str] = field(default_factory=list)
    scopes: list[str] | None = None


def make_signed_url_app(
    *,
    principal: _Principal | None = None,
    public: bool = True,
    tenant_id: str | None = "tenant-1",
    public_base_url: str = "",
    forwarded_host_allowlist: list[str] | None = None,
) -> FastAPI:
    app = FastAPI(dependencies=[Depends(token_route_guard)])
    app.state.host = SimpleNamespace(
        settings=HostSettings(
            _env_file=None,
            public_base_url=public_base_url,
            forwarded_host_allowlist=forwarded_host_allowlist or [],
        )
    )
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(secret_key=SECRET_1, i18n_default_locale="en"),
        tenancy="multi",
    )
    app.state.public_routes = PublicRouteRegistry()
    if public:
        app.state.public_routes.add_prefix("/api/signed/", methods={"GET"})

    router = APIRouter(prefix="/api/signed")

    @router.get("/download")
    async def download(
        request: Request,
        verified: SignedUrlVerification = Depends(RequiresSignedUrl("exports.download")),
    ) -> dict:
        return {"purpose": verified.purpose, "user": getattr(request.state.user, "id", None)}

    @router.get("/mint-url")
    async def mint_url(request: Request) -> dict:
        return {
            "url": build_temporary_signed_url(
                "/api/signed/download",
                purpose="exports.download",
                expires_in=timedelta(minutes=5),
                request=request,
            )
        }

    app.include_router(router)
    app.add_middleware(RequestLoggingMiddleware)

    @app.middleware("http")
    async def inject_context(request: Request, call_next):
        request.state.user = principal
        request.state.tenant_id = tenant_id
        request.scope.setdefault("state", {})["auth_public"] = public
        return await call_next(request)

    install_openapi_filter(app)
    return app


async def test_ambient_api_token_demoted_on_public_and_refused_on_non_public() -> None:
    token = _Principal(id="tok-user", roles=["admin"], scopes=["*"])
    signed = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )

    public_app = make_signed_url_app(principal=token, public=True, tenant_id="tenant-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=public_app), base_url="https://app.example.com"
    ) as client:
        resp = await client.get(signed)
    assert resp.status_code == 200
    assert resp.json()["user"] is None

    private_app = make_signed_url_app(principal=token, public=False, tenant_id="tenant-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=private_app), base_url="https://app.example.com"
    ) as client:
        resp_private = await client.get(signed)
    assert resp_private.status_code == 403


def test_sm031_openapi_and_token_gate_metadata() -> None:
    app = make_signed_url_app(public=True)
    app.add_api_route(
        "/api/private/signed",
        lambda: {"ok": True},
        methods=["GET"],
        dependencies=[
            Depends(RequiresSignedUrl("private.read")),
            Depends(TokenAllowed()),
            Depends(RequiresPermission("x.read")),
        ],
    )
    assert check_unguarded_api_routes(app) == []

    private_route = next(r for r in app.routes if getattr(r, "path", "") == "/api/private/signed")
    assert GATE_SIGNED_URL in dependant_gate_kinds(private_route.dependant)
    assert route_admits_tokens(private_route) is False

    schema = app.openapi()
    assert schema["components"]["securitySchemes"][SIGNED_URL_SCHEME] == {
        "type": "apiKey",
        "in": "query",
        "name": "signature",
    }
    pub_op = schema["paths"]["/api/signed/download"]["get"]
    assert pub_op["x-sm-token"] is False
    assert pub_op["security"] == [{SIGNED_URL_SCHEME: []}]

    priv_op = schema["paths"]["/api/private/signed"]["get"]
    assert priv_op["x-sm-token"] is False
    assert priv_op["security"] == [{SESSION_SCHEME: [], SIGNED_URL_SCHEME: []}]


async def test_origin_helpers_never_trust_raw_host_or_x_forwarded_host() -> None:
    app_bare = make_signed_url_app(public_base_url="", forwarded_host_allowlist=[])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_bare), base_url="https://evil.example.net"
    ) as client:
        r_bare = await client.get(
            "/api/signed/mint-url",
            headers={"X-Forwarded-Host": "attacker.invalid"},
        )
    assert r_bare.json()["url"].startswith("/api/signed/download?")

    app_pub = make_signed_url_app(public_base_url="https://portal.example.org")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_pub), base_url="https://evil.example.net"
    ) as client:
        r_pub = await client.get("/api/signed/mint-url")
    assert r_pub.json()["url"].startswith("https://portal.example.org/api/signed/download?")

    app_allow = make_signed_url_app(forwarded_host_allowlist=["trusted.example.org"])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_allow), base_url="https://trusted.example.org"
    ) as client:
        r_allow = await client.get("/api/signed/mint-url")
    assert r_allow.json()["url"].startswith("https://trusted.example.org/api/signed/download?")

    with pytest.raises(ValueError, match="relative path"):
        build_signed_url("https://evil.example/api/x", purpose="x.read", app=app_pub)


async def test_request_logging_omits_query_string_and_sentry_scrubs_signature(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    sig_value = signed.split("signature=")[1]

    with caplog.at_level(logging.DEBUG, logger="simple_module.request"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
        ) as client:
            resp = await client.get(signed)
    assert resp.status_code == 200
    assert caplog.records
    for record in caplog.records:
        assert sig_value not in str(record.getMessage())
        assert sig_value not in str(getattr(record, "path", ""))
        assert "?" not in str(getattr(record, "path", ""))

    scrubbed = scrub_text(f"GET https://app.example.com{signed}")
    assert sig_value not in scrubbed
    assert f"signature={REDACTED}" in scrubbed
