"""Demo write allowlist: route rules and principal predicates (#1216)."""

from __future__ import annotations

import pytest
from users.contracts import allow_demo_write, allow_demo_write_predicate
from users.core.constants import ADMIN_ROLE_NAME, USER_ROLE_NAME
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

    # Non-matching path stays blocked.
    wrong_path = await demo_client.post("/api/sandbox/prod-42")
    assert wrong_path.status_code == 403
    assert wrong_path.json()["detail"] == DEMO_READ_ONLY_DETAIL

    # Wrong method on matching path stays blocked.
    wrong_method = await demo_client.delete("/api/sandbox/demo-42")
    assert wrong_method.status_code == 403
    assert wrong_method.json()["detail"] == DEMO_READ_ONLY_DETAIL

    # Unrelated write route (profile/admin) stays blocked.
    profile = await demo_client.patch("/api/users/me", json={"full_name": "Owned"})
    assert profile.status_code == 403


async def test_async_predicate_scopes_writes_by_resource_and_principal(demo_app, demo_client):
    @demo_app.post("/api/campaigns/{slug}/annotate")
    async def annotate(slug: str):
        return {"slug": slug}

    seen: list[tuple[str, str]] = []

    async def allow_sandbox_campaign(request, principal) -> bool:
        seen.append((request.url.path, principal.id))
        return request.url.path == "/api/campaigns/sandbox/annotate"

    allow_demo_write_predicate(demo_app, allow_sandbox_campaign)

    await demo_client.post(f"/api/users/auth/demo/{ADMIN_ROLE_NAME}")

    ok = await demo_client.post("/api/campaigns/sandbox/annotate")
    assert ok.status_code == 200
    assert ok.json() == {"slug": "sandbox"}
    assert seen and seen[0][0] == "/api/campaigns/sandbox/annotate"

    blocked = await demo_client.post("/api/campaigns/live/annotate")
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == DEMO_READ_ONLY_DETAIL

    admin_blocked = await demo_client.patch("/api/users/me", json={"full_name": "Owned"})
    assert admin_blocked.status_code == 403


async def test_sync_predicate_and_wildcard_method(demo_app, demo_client):
    @demo_app.put("/api/playground/state")
    async def put_state():
        return {"ok": True}

    allow_demo_write(demo_app, "*", r"/api/playground/state")
    await demo_client.post(f"/api/users/auth/demo/{USER_ROLE_NAME}")

    res = await demo_client.put("/api/playground/state")
    assert res.status_code == 200


async def test_traversal_path_never_matches_route_allowlist(demo_app):
    allow_demo_write(demo_app, "POST", r"/api/sandbox/.*")
    assert not demo_app.state.users.demo_write_allowlist.matches_route(
        "POST", "/api/sandbox/../users/me"
    )


def test_allowlist_validation_errors(demo_app):
    with pytest.raises(ValueError):
        allow_demo_write(demo_app, "  ", r"/api/sandbox")
    with pytest.raises(TypeError):
        allow_demo_write_predicate(demo_app, "not-callable")  # type: ignore[arg-type]
