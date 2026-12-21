"""The token form gets scopes grouped and labelled from the permission catalogue."""

from _api_tokens_support import INERTIA_HEADERS


async def test_index_page_groups_scopes_with_labels(actor):
    async with actor(admin=True) as a:
        resp = await a.client.get("/api-tokens/", headers=INERTIA_HEADERS)
    assert resp.status_code == 200, resp.text
    props = resp.json()["props"]
    groups = props["scope_groups"]
    assert groups, "no scope groups"
    flat = [s["key"] for g in groups for s in g["scopes"]]
    # Same scopes as the flat list, each exactly once, never anything extra.
    assert sorted(flat) == sorted(props["scopes"])
    assert len(flat) == len(set(flat))
    group = next(g for g in groups if "api_tokens.use" in [s["key"] for s in g["scopes"]])
    assert group["label"]
    assert [g["label"].lower() for g in groups] == sorted(g["label"].lower() for g in groups)


async def test_a_user_only_gets_groups_for_scopes_they_hold(actor):
    async with actor(admin=False) as a:
        resp = await a.client.get("/api-tokens/", headers=INERTIA_HEADERS)
    assert resp.status_code == 200, resp.text
    props = resp.json()["props"]
    flat = {s["key"] for g in props["scope_groups"] for s in g["scopes"]}
    assert flat == set(props["scopes"])


async def test_admin_page_has_groups_too(actor):
    async with actor(admin=True) as a:
        resp = await a.client.get("/admin/api-tokens/", headers=INERTIA_HEADERS)
    assert resp.status_code == 200, resp.text
    assert resp.json()["props"]["scope_groups"]
