"""Tests for hosting RequiresSignedUrl route verification, rotation, and headers (#1349)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from simple_module_core.runtime.signed_urls import (
    SignedUrlVerification,
    sign_temporary_url,
    sign_url,
)
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_hosting.auth.signed_urls import (
    RequiresSignedUrl,
    build_temporary_signed_url,
)
from simple_module_hosting.auth.token_guard import token_route_guard
from simple_module_hosting.boot._openapi import install_openapi_filter
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_hosting.observability._observability import RequestLoggingMiddleware
from simple_module_hosting.pipeline._security_headers import SecurityHeadersMiddleware

SECRET_1 = "hosting-secret-primary-0123456789"
SECRET_2 = "hosting-secret-previous-9876543210"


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
    secrets: tuple[str, ...] = (SECRET_1,),
    public_base_url: str = "",
    forwarded_host_allowlist: list[str] | None = None,
) -> FastAPI:
    app = FastAPI(dependencies=[Depends(token_route_guard)])
    host_settings = HostSettings(
        _env_file=None,
        public_base_url=public_base_url,
        forwarded_host_allowlist=forwarded_host_allowlist or [],
    )
    app.state.host = SimpleNamespace(settings=host_settings)
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(
            secret_key=secrets[0],
            previous_secret_keys=secrets[1:],
            i18n_default_locale="en",
        ),
        tenancy="multi",
    )
    app.state.public_routes = PublicRouteRegistry()
    if public:
        app.state.public_routes.add_prefix("/api/signed/", methods={"GET", "POST"})

    router = APIRouter(prefix="/api/signed")

    @router.get("/download")
    async def download(
        request: Request,
        verified: SignedUrlVerification = Depends(RequiresSignedUrl("exports.download")),
    ) -> dict:
        return {
            "purpose": verified.purpose,
            "tenant_id": verified.tenant_id,
            "key_index": verified.key_index,
            "user": getattr(request.state.user, "id", None),
        }

    @router.get("/raw-response", dependencies=[Depends(RequiresSignedUrl("exports.raw"))])
    async def raw_response() -> JSONResponse:
        return JSONResponse({"ok": True})

    @router.get(
        "/permanent",
        dependencies=[Depends(RequiresSignedUrl("exports.perm", allow_permanent=True))],
    )
    async def permanent() -> dict:
        return {"ok": True}

    @router.get(
        "/unbound",
        dependencies=[Depends(RequiresSignedUrl("exports.unbound", bind_tenant=False))],
    )
    async def unbound() -> dict:
        return {"ok": True}

    @router.post(
        "/action",
        dependencies=[Depends(RequiresSignedUrl("exports.action", methods=("POST",)))],
    )
    async def action() -> dict:
        return {"ok": True}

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
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestLoggingMiddleware)

    @app.middleware("http")
    async def inject_context(request: Request, call_next):
        request.state.user = principal
        request.state.tenant_id = tenant_id
        request.scope.setdefault("state", {})["auth_public"] = public
        return await call_next(request)

    install_openapi_filter(app)
    return app


async def test_valid_temporary_url_and_security_headers() -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed = sign_temporary_url(
        "/api/signed/download?file=report.csv",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        resp = await client.get(signed)
    assert resp.status_code == 200
    assert resp.json() == {
        "purpose": "exports.download",
        "tenant_id": "tenant-1",
        "key_index": 0,
        "user": None,
    }
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "private, no-store"


async def test_raw_json_response_and_403_carry_security_headers() -> None:
    app = make_signed_url_app(tenant_id="tenant-1")
    signed = sign_temporary_url(
        "/api/signed/raw-response",
        secret=SECRET_1,
        purpose="exports.raw",
        tenant_id="tenant-1",
        expires_in=300,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        ok = await client.get(signed)
        bad = await client.get("/api/signed/raw-response")
    assert ok.status_code == 200
    assert ok.headers["referrer-policy"] == "no-referrer"
    assert ok.headers["cache-control"] == "private, no-store"
    assert bad.status_code == 403
    assert bad.headers["referrer-policy"] == "no-referrer"
    assert bad.headers["cache-control"] == "private, no-store"


async def test_tampered_cross_tenant_permanent_methods_and_key_rotation() -> None:
    app = make_signed_url_app(tenant_id="tenant-1", secrets=(SECRET_1, SECRET_2))
    rotated_url = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_2,
        purpose="exports.download",
        tenant_id="tenant-1",
        expires_in=300,
    )
    wrong_tenant_url = sign_temporary_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-2",
        expires_in=300,
    )
    perm_on_temp_route = sign_url(
        "/api/signed/download",
        secret=SECRET_1,
        purpose="exports.download",
        tenant_id="tenant-1",
    )
    perm_allowed = sign_url(
        "/api/signed/permanent",
        secret=SECRET_1,
        purpose="exports.perm",
        tenant_id="tenant-1",
    )
    unbound_url = sign_temporary_url(
        "/api/signed/unbound",
        secret=SECRET_1,
        purpose="exports.unbound",
        tenant_id=None,
        expires_in=300,
    )
    post_ok = sign_temporary_url(
        "/api/signed/action",
        secret=SECRET_1,
        purpose="exports.action",
        method="POST",
        tenant_id="tenant-1",
        expires_in=300,
    )
    post_wrong_method_sig = sign_temporary_url(
        "/api/signed/action",
        secret=SECRET_1,
        purpose="exports.action",
        method="GET",
        tenant_id="tenant-1",
        expires_in=300,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.example.com"
    ) as client:
        r_rot = await client.get(rotated_url)
        r_extra = await client.get(rotated_url + "&extra=1")
        r_tenant = await client.get(wrong_tenant_url)
        r_perm_denied = await client.get(perm_on_temp_route)
        r_perm_ok = await client.get(perm_allowed)
        r_unbound = await client.get(unbound_url)
        r_post_ok = await client.post(post_ok)
        r_post_wrong = await client.post(post_wrong_method_sig)

    assert r_rot.status_code == 200 and r_rot.json()["key_index"] == 1
    assert r_extra.status_code == 403
    assert r_tenant.status_code == 403
    assert r_perm_denied.status_code == 403
    assert r_perm_ok.status_code == 200
    assert r_unbound.status_code == 200
    assert r_post_ok.status_code == 200
    assert r_post_wrong.status_code == 403
