"""Demo write allowlist: route rules and principal predicates (#1216)."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI, Request
from simple_module_db.scoping.tenancy import current_tenant_id
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.config.settings import Settings
from starlette.routing import get_route_path
from users.contracts import allow_demo_write, allow_demo_write_predicate
from users.core.constants import ADMIN_ROLE_NAME, USER_ROLE_NAME
from users.demo import SESSION_DEMO_KEY
from users.demo.guard import DEMO_READ_ONLY_DETAIL


async def test_route_allowlist_permits_matching_method_and_path_only(demo_app, demo_client):
    @demo_app.post("/api/sandbox/{item_id}")
    async def create_sandbox_item(item_id: str):
        return {"created": item_id}

    @demo_app.delete("/api/sandbox/{item_id}")
    async def delete_sandbox_item(item_id: str):
        return {"deleted": item_id}

    allow_demo_write(demo_app, "POST", r"/api/sandbox/demo-[0-9]+")

    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")

    allowed = await demo_client.post("/api/sandbox/demo-42")
    assert allowed.status_code == 200
    assert allowed.json() == {"created": "demo-42"}

    wrong_path = await demo_client.post("/api/sandbox/prod-42")
    assert wrong_path.status_code == 403
    assert wrong_path.json()["detail"] == DEMO_READ_ONLY_DETAIL

    wrong_method = await demo_client.delete("/api/sandbox/demo-42")
    assert wrong_method.status_code == 403
    assert wrong_method.json()["detail"] == DEMO_READ_ONLY_DETAIL

    profile = await demo_client.patch("/api/users/me", json={"full_name": "Owned"})
    assert profile.status_code == 403


async def test_wildcard_method_route_allowlist(demo_app, demo_client):
    @demo_app.put("/api/playground/state")
    async def put_state():
        return {"ok": True}

    allow_demo_write(demo_app, "*", r"/api/playground/state")
    # Route regex and predicates compose as OR: a matching regex still allows
    # the write even when a predicate returns False.
    allow_demo_write_predicate(demo_app, lambda request, principal: False)
    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")

    res = await demo_client.put("/api/playground/state")
    assert res.status_code == 200


async def test_async_predicate_receives_route_params_and_app_relative_path(demo_app, demo_client):
    from fastapi import APIRouter

    router = APIRouter(prefix="/api/campaigns")

    @router.post("/{slug}/annotate")
    async def annotate(slug: str):
        return {"slug": slug}

    demo_app.include_router(router)

    seen: list[tuple[str, str | None, str]] = []

    async def allow_sandbox_campaign(request, principal) -> bool:
        route_path = request.state.demo_route_path
        assert route_path == get_route_path(request.scope)
        seen.append((route_path, request.path_params.get("slug"), principal.id))
        return request.path_params.get("slug") == "sandbox"

    allow_demo_write_predicate(demo_app, allow_sandbox_campaign)

    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")

    ok = await demo_client.post("/api/campaigns/sandbox/annotate")
    assert ok.status_code == 200
    assert ok.json() == {"slug": "sandbox"}
    assert seen and seen[0][:2] == ("/api/campaigns/sandbox/annotate", "sandbox")

    blocked = await demo_client.post("/api/campaigns/live/annotate")
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == DEMO_READ_ONLY_DETAIL

    admin_blocked = await demo_client.patch("/api/users/me", json={"full_name": "Owned"})
    assert admin_blocked.status_code == 403


async def test_sync_predicate_scopes_writes_by_principal(demo_app, demo_client):
    @demo_app.post("/api/sandbox/submit")
    async def submit():
        return {"submitted": True}

    def allow_standard_demo_only(request, principal) -> bool:
        return (
            request.state.demo_route_path == "/api/sandbox/submit"
            and ADMIN_ROLE_NAME not in principal.roles
        )

    allow_demo_write_predicate(demo_app, allow_standard_demo_only)

    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")
    user_res = await demo_client.post("/api/sandbox/submit")
    assert user_res.status_code == 200

    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")
    admin_res = await demo_client.post("/api/sandbox/submit")
    assert admin_res.status_code == 403
    assert admin_res.json()["detail"] == DEMO_READ_ONLY_DETAIL


async def test_demo_mode_off_with_predicate_keeps_existing_demo_admin_read_only(
    demo_app, demo_client
):
    allow_demo_write_predicate(demo_app, lambda request, principal: False)

    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")
    demo_app.state.users.settings.demo_mode = False
    demo_app.state.users.demo_user_ids = ()

    res = await demo_client.patch("/api/users/me", json={"full_name": "Owned"})
    assert res.status_code == 403
    assert res.json()["detail"] == DEMO_READ_ONLY_DETAIL


async def test_lapsed_and_stamp_only_demo_sessions_cannot_hit_public_post_with_predicate(
    demo_app, demo_client
):
    @demo_app.post("/api/public/ping")
    async def public_ping():
        return {"ok": True}

    demo_app.state.public_routes.add_prefix("/api/public/")
    allow_demo_write_predicate(demo_app, lambda request, principal: False)

    # 1. Active demo session whose underlying identity is revoked/expired
    # (session version mismatch clears the stamp during auth resolution).
    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")
    from sqlalchemy import update
    from users.models.user import User

    async with demo_app.state.sm.db.session_factory() as session:
        await session.execute(update(User).values(session_version=99))
        await session.commit()
    from users.accounts.session_version_cache import clear_session_version_cache

    clear_session_version_cache()

    expired = await demo_client.post("/api/public/ping")
    assert expired.status_code == 403
    assert expired.json()["detail"] == DEMO_READ_ONLY_DETAIL

    # Expired demo session on a protected write also keeps the demo refusal.
    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")
    async with demo_app.state.sm.db.session_factory() as session:
        await session.execute(update(User).values(session_version=100))
        await session.commit()
    clear_session_version_cache()
    protected_expired = await demo_client.patch("/api/users/me", json={"full_name": "Owned"})
    assert protected_expired.status_code == 403
    assert protected_expired.json()["detail"] == DEMO_READ_ONLY_DETAIL

    # 2. Stamp-only session (no user_id in session, only the demo stamp).
    @demo_app.get("/api/public/stamp-only")
    async def stamp_only(request: Request):
        request.session.clear()
        request.session[SESSION_DEMO_KEY] = True
        return {"stamped": True}

    stamp_res = await demo_client.get("/api/public/stamp-only")
    assert stamp_res.status_code == 200
    stamped = await demo_client.post("/api/public/ping")
    assert stamped.status_code == 403
    assert stamped.json()["detail"] == DEMO_READ_ONLY_DETAIL


async def test_predicate_runs_after_tenant_middleware():
    from _users_app_builders import _seed_roles, _setup_app_db

    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        environment="testing",
        secret_key="x" * 32,
        multi_tenant=True,
    )
    app = create_app(settings)
    await _setup_app_db(app)

    async def _resolve_tenant(request: Request) -> str | None:
        return request.headers.get("X-Tenant-ID")

    app.state.tenant_resolver = _resolve_tenant
    seen_tenants: list[str | None] = []

    @app.post("/api/sandbox/tenant-check")
    async def tenant_check():
        return {"tenant": current_tenant_id.get()}

    async def tenant_aware_predicate(request, principal) -> bool:
        seen_tenants.append(current_tenant_id.get())
        return current_tenant_id.get() == "sandbox-tenant"

    allow_demo_write_predicate(app, tenant_aware_predicate)

    async with app.router.lifespan_context(app):
        await _seed_roles(app)
        app.state.users.settings.demo_mode = True
        app.state.users.settings.demo_read_only = True
        app.state.users.settings.demo_admin_email = "demo-admin@example.com"
        from users.demo import ensure_demo_users

        await ensure_demo_users(app)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            login = await client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")
            assert login.status_code == 204

            ok = await client.post(
                "/api/sandbox/tenant-check", headers={"X-Tenant-ID": "sandbox-tenant"}
            )
            assert ok.status_code == 200
            assert ok.json() == {"tenant": "sandbox-tenant"}

            denied = await client.post(
                "/api/sandbox/tenant-check", headers={"X-Tenant-ID": "prod-tenant"}
            )
            assert denied.status_code == 403
            assert seen_tenants == ["sandbox-tenant", "prod-tenant"]


async def test_mounted_root_path_and_dot_segment_traversal_through_middleware(
    demo_app, demo_client
):
    from users.demo.guard import DemoReadOnlyMiddleware

    allow_demo_write(demo_app, "POST", r"/api/sandbox/.*")
    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")

    async def _send_through_guard(path: str, *, root_path: str = "/app") -> int:
        reached = False

        async def downstream(scope, receive, send):
            nonlocal reached
            reached = True
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        mw = DemoReadOnlyMiddleware(downstream)
        statuses: list[int] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                statuses.append(message["status"])

        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
            "root_path": root_path,
            "headers": [],
            "app": demo_app,
            "session": {SESSION_DEMO_KEY: True},
        }
        await mw(scope, receive, send)
        assert reached == (statuses == [200])
        return statuses[0]

    assert isinstance(demo_app, FastAPI)
    assert await _send_through_guard("/app/api/sandbox/item") == 200
    assert await _send_through_guard("/app/api/sandbox/../users/me") == 403


def test_allowlist_validation_errors(demo_app):
    with pytest.raises(ValueError):
        allow_demo_write(demo_app, "  ", r"/api/sandbox")
    with pytest.raises(TypeError):
        allow_demo_write_predicate(demo_app, "not-callable")  # type: ignore[arg-type]
