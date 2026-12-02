"""Shared FastAPI test harness for hosting signed-URL tests (#1349)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from simple_module_core.runtime.signed_urls import SignedUrlVerification
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_hosting.auth.signed_urls import (
    RequiresSignedUrl,
    build_temporary_signed_url,
)
from simple_module_hosting.auth.token_guard import token_route_guard
from simple_module_hosting.boot._openapi import install_openapi_filter
from simple_module_hosting.config.settings import Settings
from simple_module_hosting.error_handling._error_handlers import unhandled_exception_handler
from simple_module_hosting.observability._observability import RequestLoggingMiddleware
from simple_module_hosting.pipeline._security_headers import SecurityHeadersMiddleware

SECRET_1 = "hosting-secret-primary-0123456789"
SECRET_2 = "hosting-secret-previous-9876543210"


@dataclass
class Principal:
    id: str = "u1"
    roles: list[str] = field(default_factory=lambda: ["user"])
    permissions: list[str] = field(default_factory=list)
    scopes: list[str] | None = None


def make_signed_url_app(
    *,
    principal: Principal | None = None,
    public: bool = True,
    tenant_id: str | None = "tenant-1",
    secrets: tuple[str, ...] = (SECRET_1,),
    public_base_url: str = "",
    forwarded_host_allowlist: list[str] | None = None,
) -> FastAPI:
    app = FastAPI(dependencies=[Depends(token_route_guard)])
    settings = Settings(
        _env_file=None,
        secret_key=secrets[0],
        previous_secret_keys=secrets[1:],
        public_base_url=public_base_url,
        forwarded_host_allowlist=forwarded_host_allowlist or [],
    )
    app.state.host = SimpleNamespace(settings=settings)
    app.state.sm = SimpleNamespace(settings=settings, tenancy="multi")
    app.state.public_routes = PublicRouteRegistry()
    if public:
        app.state.public_routes.add_prefix("/api/signed/", methods={"GET", "POST"})

    router = APIRouter(prefix="/api/signed")

    @router.get("/download")
    async def download(
        request: Request,
        mode: str | None = None,
        verified: SignedUrlVerification = Depends(RequiresSignedUrl("exports.download")),
    ) -> dict:
        return {
            "purpose": verified.purpose,
            "tenant_id": verified.tenant_id,
            "key_index": verified.key_index,
            "user": getattr(request.state.user, "id", None),
            "mode": mode,
        }

    @router.get("/files/{key:path}")
    async def download_file(
        key: str,
        verified: SignedUrlVerification = Depends(RequiresSignedUrl("files.download")),
    ) -> dict:
        return {"key": key, "path": verified.path}

    @router.get("/raw-response", dependencies=[Depends(RequiresSignedUrl("exports.raw"))])
    async def raw_response() -> JSONResponse:
        return JSONResponse({"ok": True})

    @router.get("/stream", dependencies=[Depends(RequiresSignedUrl("exports.stream"))])
    async def stream() -> StreamingResponse:
        async def chunks():
            yield b"hello"

        return StreamingResponse(chunks(), media_type="text/plain")

    @router.get("/crash", dependencies=[Depends(RequiresSignedUrl("exports.crash"))])
    async def crash() -> dict:
        raise RuntimeError("boom after verification")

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
    app.add_exception_handler(Exception, unhandled_exception_handler)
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
