"""Authenticated HTML cache-control and default Inertia history encryption (#1232)."""

from __future__ import annotations

import httpx
from fastapi import FastAPI
from simple_module_inertia.protocol.middleware import InertiaMiddleware
from starlette.responses import HTMLResponse


def _make_html_app(*, authenticated: bool) -> FastAPI:
    app = FastAPI()

    @app.get("/page")
    async def page():
        return HTMLResponse("<html><body>hello</body></html>", headers={"ETag": '"v1"'})

    class _SetUser:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if authenticated:
                scope.setdefault("state", {})["user"] = {"id": "u-1"}
            await self.inner(scope, receive, send)

    app.add_middleware(_SetUser)
    app.add_middleware(InertiaMiddleware)
    return app


async def test_authenticated_html_sets_private_no_store_and_strips_etag():
    app = _make_html_app(authenticated=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get("/page")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "private, no-store"
    assert "etag" not in resp.headers


async def test_anonymous_html_preserves_cache_headers():
    app = _make_html_app(authenticated=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get("/page")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") is None
    assert resp.headers.get("etag") == '"v1"'
