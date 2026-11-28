"""Tests for /users/login?next= query parameter handling (#1232)."""

from __future__ import annotations

from simple_module_test import inertia_headers, inertia_page


async def test_login_page_honors_same_origin_next_query_param(users_app, anon_client):
    resp = await anon_client.get(
        "/users/login?next=/campaigns/42?tab=map", headers=inertia_headers(users_app)
    )
    assert resp.status_code == 200
    assert inertia_page(resp).props["login_redirect_url"] == "/campaigns/42?tab=map"

    # Reloading /users/login without ?next= keeps the stashed target in session.
    reload_resp = await anon_client.get("/users/login", headers=inertia_headers(users_app))
    assert reload_resp.status_code == 200
    assert inertia_page(reload_resp).props["login_redirect_url"] == "/campaigns/42?tab=map"


async def test_login_page_rejects_unsafe_next_query_param(users_app, anon_client):
    resp = await anon_client.get(
        "/users/login?next=//evil.example/phish", headers=inertia_headers(users_app)
    )
    assert resp.status_code == 200
    assert inertia_page(resp).props["login_redirect_url"] != "//evil.example/phish"
