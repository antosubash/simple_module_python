"""Mixed sync and async principal_guards ordering and short-circuiting."""

from __future__ import annotations

import httpx
from auth.contracts.schemas import UserContext
from auth.core.state import AuthState
from auth.web.middleware import AuthMiddleware
from fastapi import FastAPI
from simple_module_core.web.public_routes import PublicRouteRegistry
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import JSONResponse

_USER = UserContext(id="u-1", email="u@example.com", name="Test User", roles=["user"])


class _Provider:
    async def resolve_user(self, request):
        return _USER

    def get_login_url(self, request, next_url=None):
        return "/login"


def _make_app(guards):
    app = FastAPI()
    app.state.public_routes = PublicRouteRegistry()
    app.state.auth = AuthState(auth_provider=_Provider(), principal_guards=list(guards))

    @app.post("/api/action")
    async def action():
        return {"ok": True}

    app.add_middleware(AuthMiddleware)
    app.add_middleware(SessionMiddleware, secret_key="s" * 32)
    return app


async def test_principal_guards_run_sync_and_async_in_order_and_short_circuit():
    order: list[str] = []

    def sync_allow(request):
        order.append("sync_allow")
        return

    async def async_refuse(request):
        order.append("async_refuse")
        return JSONResponse({"detail": "BLOCKED"}, status_code=403)

    def never_called(request):
        order.append("never_called")
        return

    app = _make_app([sync_allow, async_refuse, never_called])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post("/api/action")

    assert res.status_code == 403
    assert res.json() == {"detail": "BLOCKED"}
    assert order == ["sync_allow", "async_refuse"]


async def test_principal_guards_pass_when_all_sync_and_async_return_none():
    order: list[str] = []

    async def async_ok(request):
        order.append("async_ok")
        return

    def sync_ok(request):
        order.append("sync_ok")
        return

    app = _make_app([async_ok, sync_ok])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post("/api/action")

    assert res.status_code == 200
    assert order == ["async_ok", "sync_ok"]
