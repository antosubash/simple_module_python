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
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-security-policy", _SANDBOX_CSP.encode("latin-1"))],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        messages.append(message)

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/", exempt_frame_options=True)
    middleware = SecurityHeadersMiddleware(raw_app, csp_registry=registry)
    await middleware({"type": "http", "path": "/p/../admin"}, None, send)

    csp_headers = [v for k, v in messages[0]["headers"] if k.lower() == b"content-security-policy"]
    headers = dict(messages[0]["headers"])
    assert len(csp_headers) == 2
    assert headers[b"x-frame-options"] == b"SAMEORIGIN"


async def test_exempt_prefix_uses_app_relative_route_path_with_root_path():
    async def send_sandbox(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-security-policy", _SANDBOX_CSP.encode("latin-1"))],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/", exempt_frame_options=True)
    middleware = SecurityHeadersMiddleware(send_sandbox, csp_registry=registry)

    # Deployment mounted at /p: /p/admin has app-relative path /admin, NOT exempt.
    async def _run(scope: dict) -> list[tuple[bytes, bytes]]:
        out: list[dict] = []

        async def _capture(msg: dict) -> None:
            out.append(msg)

        await middleware(scope, None, _capture)
        return out[0]["headers"]

    unrelated_hdrs = await _run({"type": "http", "root_path": "/p", "path": "/p/admin"})
    unrelated_csp = [v for k, v in unrelated_hdrs if k.lower() == b"content-security-policy"]
    assert len(unrelated_csp) == 2
    assert dict(unrelated_hdrs)[b"x-frame-options"] == b"SAMEORIGIN"

    # Deployment mounted at /site: /site/p/embed has app-relative path /p/embed, exempt.
    prefixed_hdrs = await _run({"type": "http", "root_path": "/site", "path": "/site/p/embed"})
    prefixed_csp = [v for k, v in prefixed_hdrs if k.lower() == b"content-security-policy"]
    assert prefixed_csp == [_SANDBOX_CSP.encode("latin-1")]
    assert b"x-frame-options" not in dict(prefixed_hdrs)


async def test_exempt_prefix_keeps_host_headers_when_response_has_no_csp_and_preserves_304():
    def _resp(status: int = 200, csp: str | None = None):
        hdrs = {"Content-Security-Policy": csp} if csp is not None else None
        return HTMLResponse("ok", status_code=status, headers=hdrs)

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/", exempt_frame_options=True)
    bad_csps = {
        "blank": "   ",
        "delim": " ; , ; ",
        "unknown": "default_src 'none'",
        "bare-tt": "require-trusted-types-for",
        "upper-tt": "require-trusted-types-for 'SCRIPT'",
        "dup-tt": "require-trusted-types-for; require-trusted-types-for 'script'",
    }
    app = SecurityHeadersMiddleware(
        Starlette(
            routes=[
                Route("/p/missing", lambda _r: _resp(404)),
                *[Route(f"/p/{k}", lambda _r, v=v: _resp(csp=v)) for k, v in bad_csps.items()],
                Route("/p/empty-src", lambda _r: _resp(csp="script-src")),
                Route("/p/cached", lambda _r: PlainTextResponse("", status_code=304)),
                Route(
                    "/p/cached-xfo",
                    lambda _r: PlainTextResponse(
                        "",
                        status_code=304,
                        headers={
                            "X-Frame-Options": "ALLOWALL",
                            "Content-Security-Policy": "require-trusted-types-for",
                        },
                    ),
                ),
            ]
        ),
        csp_registry=registry,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        missing = await client.get("/p/missing")
        bad_resps = [await client.get(f"/p/{k}") for k in bad_csps]
        empty_src = await client.get("/p/empty-src")
        not_mod = await client.get("/p/cached")
        not_mod_xfo = await client.get("/p/cached-xfo")

    assert missing.status_code == 404
    assert "script-src 'self' 'nonce-" in missing.headers["content-security-policy"]
    assert missing.headers["x-frame-options"] == "SAMEORIGIN"
    assert empty_src.headers.get_list("content-security-policy") == ["script-src"]
    assert "x-frame-options" not in empty_src.headers

    for empty_resp in bad_resps:
        assert any(
            "script-src 'self' 'nonce-" in v
            for v in empty_resp.headers.get_list("content-security-policy")
        )
        assert empty_resp.headers["x-frame-options"] == "SAMEORIGIN"

    for cached_resp in (not_mod, not_mod_xfo):
        assert cached_resp.status_code == 304
        assert "content-security-policy" not in cached_resp.headers
        assert "x-frame-options" not in cached_resp.headers


async def test_iterator_backed_asgi_headers_are_preserved():
    captured: list[dict] = []

    async def raw_app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": iter(
                    [
                        (b"content-type", b"text/html"),
                        (b"etag", b'"v1"'),
                        (b"content-security-policy", _SANDBOX_CSP.encode("latin-1")),
                    ]
                ),
            }
        )
        await send({"type": "http.response.body", "body": b""})

    async def capture(message: dict) -> None:
        captured.append(message)

    registry = CspSourceRegistry()
    registry.exempt_prefix("/p/", exempt_frame_options=True)
    middleware = SecurityHeadersMiddleware(raw_app, csp_registry=registry)
    await middleware({"type": "http", "path": "/p/page"}, None, capture)

    headers = dict(captured[0]["headers"])
    assert headers[b"content-type"] == b"text/html"
    assert headers[b"etag"] == b'"v1"'
    assert [v for k, v in captured[0]["headers"] if k.lower() == b"content-security-policy"] == [
        _SANDBOX_CSP.encode("latin-1")
    ]
    assert b"x-frame-options" not in headers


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
