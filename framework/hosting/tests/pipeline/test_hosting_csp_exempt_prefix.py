"""Prefix CSP exemptions in SecurityHeadersMiddleware (#1284)."""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.web.csp import CspSourceRegistry
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.config.settings import Settings
from simple_module_hosting.pipeline.middleware import SecurityHeadersMiddleware
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, PlainTextResponse
from starlette.routing import Route

_SANDBOX_CSP = "sandbox allow-scripts"


async def test_exempt_prefix_keeps_route_csp_without_app_csp_and_preserves_nosniff_hsts():
    async def sandbox_page(request):
        return HTMLResponse(
            '<script>document.body.append("ran")</script>',
            headers={"Content-Security-Policy": _SANDBOX_CSP},
        )

    async def app_page(request):
        return PlainTextResponse("ok")

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/")

    app = SecurityHeadersMiddleware(
        Starlette(
            routes=[
                Route("/p/{page_id}/{rest:path}", sandbox_page),
                Route("/public", app_page),
            ]
        ),
        csp_registry=registry,
        strict_transport_security="max-age=31536000; includeSubDomains",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        exempt = await client.get("/p/abc/index.html")
        other = await client.get("/public")

    assert exempt.headers.get_list("content-security-policy") == [_SANDBOX_CSP]
    assert exempt.headers["x-content-type-options"] == "nosniff"
    assert exempt.headers["x-xss-protection"] == "0"
    assert exempt.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert exempt.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
    # Default exempt_frame_options=False keeps X-Frame-Options: SAMEORIGIN.
    assert exempt.headers["x-frame-options"] == "SAMEORIGIN"

    # Sibling non-exempt prefix still receives the full app CSP + nonce.
    assert len(other.headers.get_list("content-security-policy")) == 1
    assert "script-src 'self' 'nonce-" in other.headers["content-security-policy"]
    assert other.headers["x-frame-options"] == "SAMEORIGIN"


async def test_exempt_prefix_can_opt_out_of_x_frame_options():
    async def embeddable(request):
        return HTMLResponse("ok", headers={"Content-Security-Policy": _SANDBOX_CSP})

    async def custom_xfo(request):
        return HTMLResponse(
            "ok",
            headers={"Content-Security-Policy": _SANDBOX_CSP, "X-Frame-Options": "DENY"},
        )

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/", exempt_frame_options=True)

    app = SecurityHeadersMiddleware(
        Starlette(
            routes=[
                Route("/p/embed", embeddable),
                Route("/p/deny", custom_xfo),
            ]
        ),
        csp_registry=registry,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_embed = await client.get("/p/embed")
        r_deny = await client.get("/p/deny")

    assert "x-frame-options" not in r_embed.headers
    assert r_embed.headers["x-content-type-options"] == "nosniff"
    assert r_deny.headers.get_list("x-frame-options") == ["DENY"]


async def test_traversal_path_never_matches_exempt_prefix():
    messages = []

    async def raw_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        messages.append(message)

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/", exempt_frame_options=True)
    middleware = SecurityHeadersMiddleware(raw_app, csp_registry=registry)
    await middleware({"type": "http", "path": "/p/../admin"}, None, send)

    headers = dict(messages[0]["headers"])
    assert b"content-security-policy" in headers
    assert headers[b"x-frame-options"] == b"SAMEORIGIN"


async def test_module_register_csp_sources_exempt_prefix_end_to_end(monkeypatch):
    class SandboxModule(ModuleBase):
        meta = ModuleMeta(name="SandboxMod")

        def register_csp_sources(self, registry: CspSourceRegistry) -> None:
            registry.exempt_prefix("/p/", exempt_frame_options=True)

        def register_public_routes(self, registry) -> None:
            registry.add_prefix("/p/")

        def register_routes(self, api_router, view_router) -> None:
            @view_router.get("/p/{page_id}/index.html")
            async def serve(page_id: str):
                return HTMLResponse(
                    f"<h1>{page_id}</h1>", headers={"Content-Security-Policy": _SANDBOX_CSP}
                )

    monkeypatch.setattr(
        "simple_module_hosting.boot.app_builder.discover_modules",
        lambda *args, **kwargs: [SandboxModule()],
    )
    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        environment="production",
        secret_key="a" * 64,
        auth_provider="none",
    )
    app = create_app(settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/p/demo/index.html")
        health = await client.get("/health")

    assert resp.status_code == 200
    assert resp.headers.get_list("content-security-policy") == [_SANDBOX_CSP]
    assert "x-frame-options" not in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "script-src 'self' 'nonce-" in health.headers["content-security-policy"]
    assert health.headers["x-frame-options"] == "SAMEORIGIN"
