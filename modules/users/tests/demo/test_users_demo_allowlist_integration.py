"""Integration tests for demo write predicates: nested routers, tokens, and rate limits."""

from __future__ import annotations

import pytest
from api_tokens.core.constants import TokenKind
from api_tokens.credentials.service import ApiTokenService
from fastapi import APIRouter, Depends
from simple_module_core.web.rate_limit import RateLimitRule
from simple_module_hosting.auth.permissions import RequiresPermission
from users.auth_local.token_api import _create_token_pair
from users.contracts import allow_demo_write_predicate
from users.core.constants import ADMIN_ROLE_NAME, USER_ROLE_NAME
from users.demo import ensure_demo_users
from users.demo.guard import DEMO_READ_ONLY_DETAIL


async def test_nested_include_router_beats_overlapping_sibling_route(demo_app, demo_client):
    outer = APIRouter(prefix="/api")
    inner = APIRouter(prefix="/v1")

    @inner.post("/campaigns/{slug}/annotate")
    async def annotate(slug: str):
        return {"source": "nested", "slug": slug}

    outer.include_router(inner)

    @outer.post("/{a}/{b}/{c}/{d}")
    async def catch_all(a: str, b: str, c: str, d: str):
        return {"source": "sibling", "parts": [a, b, c, d]}

    demo_app.include_router(outer)

    seen_params: list[dict[str, str]] = []

    def allow_sandbox(request, principal) -> bool:
        seen_params.append(dict(request.path_params))
        return request.path_params.get("slug") == "sandbox"

    allow_demo_write_predicate(demo_app, allow_sandbox)

    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")

    ok = await demo_client.post("/api/v1/campaigns/sandbox/annotate")
    assert ok.status_code == 200
    assert ok.json() == {"source": "nested", "slug": "sandbox"}
    assert seen_params == [{"slug": "sandbox"}]

    denied = await demo_client.post("/api/v1/campaigns/live/annotate")
    assert denied.status_code == 403
    assert denied.json()["detail"] == DEMO_READ_ONLY_DETAIL
    assert seen_params[-1] == {"slug": "live"}


@pytest.mark.parametrize("credential", ["bearer", "pat"])
async def test_cookieless_demo_token_evaluates_predicates(demo_app, demo_client, credential):
    calls = 0

    @demo_app.post(
        "/api/sandbox/{slug}",
        dependencies=[Depends(RequiresPermission("users.manage"))],
    )
    async def write_sandbox(slug: str):
        nonlocal calls
        calls += 1
        return {"slug": slug}

    allow_demo_write_predicate(
        demo_app,
        lambda request, principal: request.path_params.get("slug") == "sandbox",
    )

    settings = demo_app.state.users.settings
    settings.demo_admin_password = "DemoPass1!"
    await ensure_demo_users(demo_app)
    user_id = demo_app.state.users.demo_user_ids[0]
    async with demo_app.state.sm.db.session_factory() as db:
        pair = await _create_token_pair(db, user_id, settings)
        _, pat = await ApiTokenService(db).create(
            kind=TokenKind.PERSONAL,
            name="demo allowlist PAT",
            scopes=["users.manage", "api_tokens.use"],
            expires_in_days=1,
            max_lifetime_days=30,
            owner_user_id=user_id,
        )
        _, limited_pat = await ApiTokenService(db).create(
            kind=TokenKind.PERSONAL,
            name="demo limited PAT",
            scopes=["api_tokens.use"],
            expires_in_days=1,
            max_lifetime_days=30,
            owner_user_id=user_id,
        )
        await db.commit()

    token = pair.access_token if credential == "bearer" else pat
    headers = {"Authorization": f"Bearer {token}"}

    allowed = await demo_client.post("/api/sandbox/sandbox", headers=headers)
    assert allowed.status_code == 200
    assert allowed.json() == {"slug": "sandbox"}
    assert calls == 1

    denied = await demo_client.post("/api/sandbox/prod", headers=headers)
    assert denied.status_code == 403
    assert denied.json()["detail"] == DEMO_READ_ONLY_DETAIL

    # A PAT lacking the route's permission is still blocked by normal authorization.
    if credential == "pat":
        no_perm = await demo_client.post(
            "/api/sandbox/sandbox", headers={"Authorization": f"Bearer {limited_pat}"}
        )
        assert no_perm.status_code == 403
        assert no_perm.json()["detail"] != DEMO_READ_ONLY_DETAIL
        assert calls == 1


async def test_rate_limit_runs_before_demo_write_predicates(demo_app, demo_client):
    @demo_app.post("/api/sandbox/limited")
    async def limited():
        return {"ok": True}

    demo_app.state.rate_limit_rules.add_exact(
        "/api/sandbox/limited",
        RateLimitRule(
            methods=frozenset({"POST"}),
            rate="2/minute",
            key="ip",
        ),
    )

    calls = 0

    def deny_all(request, principal) -> bool:
        nonlocal calls
        calls += 1
        return False

    allow_demo_write_predicate(demo_app, deny_all)
    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")

    r1 = await demo_client.post("/api/sandbox/limited")
    r2 = await demo_client.post("/api/sandbox/limited")
    r3 = await demo_client.post("/api/sandbox/limited")

    assert r1.status_code == 403
    assert r2.status_code == 403
    assert r3.status_code == 429
    # The third request hit the rate limiter before the predicate ran.
    assert calls == 2


async def test_custom_api_route_matcher_and_method_gating(demo_app, demo_client):
    from fastapi.routing import APIRoute
    from starlette.routing import Match

    class _HeaderGatedRoute(APIRoute):
        def matches(self, scope):
            headers = dict(scope.get("headers") or ())
            if headers.get(b"x-mode") != b"v2":
                return Match.NONE, {}
            return super().matches(scope)

    router_v2 = APIRouter(route_class=_HeaderGatedRoute)

    @router_v2.post("/api/items/{slug}")
    async def create_v2(slug: str):
        return {"route": "v2", "slug": slug}

    router_fallback = APIRouter()

    @router_fallback.post("/api/items/{workspace}")
    async def create_fallback(workspace: str):
        return {"route": "fallback", "workspace": workspace}

    @router_fallback.delete("/api/items/{workspace}")
    async def delete_fallback(workspace: str):
        return {"deleted": workspace}

    demo_app.include_router(router_v2)
    demo_app.include_router(router_fallback)

    allow_demo_write_predicate(
        demo_app,
        lambda request, principal: (
            request.method == "POST" and request.path_params.get("workspace") == "sandbox"
        ),
    )
    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")

    # Without X-Mode: v2, FastAPI selects router_fallback ({workspace}) — allowed.
    ok = await demo_client.post("/api/items/sandbox")
    assert ok.status_code == 200
    assert ok.json() == {"route": "fallback", "workspace": "sandbox"}

    # With X-Mode: v2, FastAPI selects router_v2 ({slug}), so workspace is absent — refused.
    denied_v2 = await demo_client.post("/api/items/sandbox", headers={"X-Mode": "v2"})
    assert denied_v2.status_code == 403
    assert denied_v2.json()["detail"] == DEMO_READ_ONLY_DETAIL

    # A second unsafe method (DELETE) on the same path stays blocked.
    denied_delete = await demo_client.delete("/api/items/sandbox")
    assert denied_delete.status_code == 403
    assert denied_delete.json()["detail"] == DEMO_READ_ONLY_DETAIL


async def test_mounted_subapp_route_params_reach_predicate(demo_app, demo_client):
    from fastapi import FastAPI
    from fastapi.routing import APIRoute

    class _RouteWithOwnMatch(APIRoute):
        def _match(self, mode: str, path: str) -> tuple[str, str]:
            return (mode, path)

    sub_app = FastAPI(root_path="/sub")

    @sub_app.post("/campaigns/{slug}/annotate")
    async def annotate(slug: str):
        return {"mounted": True, "slug": slug}

    sub_app.router.routes.append(_RouteWithOwnMatch("/custom/{slug}", annotate, methods=["POST"]))

    demo_app.mount("/sub", sub_app)
    seen: list[dict[str, str]] = []

    def allow_sandbox(request, principal) -> bool:
        seen.append(dict(request.path_params))
        return request.method == "POST" and request.path_params.get("slug") == "sandbox"

    allow_demo_write_predicate(demo_app, allow_sandbox)
    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")

    ok = await demo_client.post("/sub/campaigns/sandbox/annotate")
    assert ok.status_code == 200
    assert ok.json() == {"mounted": True, "slug": "sandbox"}
    assert seen[-1] == {"slug": "sandbox"}

    custom_ok = await demo_client.post("/sub/custom/sandbox")
    assert custom_ok.status_code == 200
    assert seen[-1] == {"slug": "sandbox"}

    denied = await demo_client.post("/sub/campaigns/live/annotate")
    assert denied.status_code == 403
    assert denied.json()["detail"] == DEMO_READ_ONLY_DETAIL


async def test_demo_pat_on_public_non_token_route_is_refused(demo_app, demo_client):
    @demo_app.post("/api/public-write/{slug}")
    async def public_write(slug: str):
        return {"slug": slug}

    demo_app.state.public_routes.add_prefix("/api/public-write/")
    allow_demo_write_predicate(demo_app, lambda request, principal: True)

    settings = demo_app.state.users.settings
    settings.demo_admin_password = "DemoPass1!"
    await ensure_demo_users(demo_app)
    user_id = demo_app.state.users.demo_user_ids[0]
    async with demo_app.state.sm.db.session_factory() as db:
        _, pat = await ApiTokenService(db).create(
            kind=TokenKind.PERSONAL,
            name="demo public-write PAT",
            scopes=["users.manage", "api_tokens.use"],
            expires_in_days=1,
            max_lifetime_days=30,
            owner_user_id=user_id,
        )
        await db.commit()

    res = await demo_client.post(
        "/api/public-write/sandbox", headers={"Authorization": f"Bearer {pat}"}
    )
    assert res.status_code == 403
    assert res.json()["detail"] == DEMO_READ_ONLY_DETAIL
