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

    too_long = "/" + ("a" * 2100)
    long_resp = await anon_client.get(
        f"/users/login?next={too_long}", headers=inertia_headers(users_app)
    )
    assert long_resp.status_code == 200
    assert inertia_page(long_resp).props["login_redirect_url"] != too_long


async def test_logout_sets_clear_history_on_next_inertia_page(users_app, admin_client):
    logout_resp = await admin_client.post("/users/logout", headers={"Origin": "http://testserver"})
    assert logout_resp.status_code == 303

    next_page = await admin_client.get("/users/login", headers=inertia_headers(users_app))
    assert next_page.status_code == 200
    assert inertia_page(next_page).clear_history is True

    # Flag is one-shot and cleared after the first post-logout render.
    second_page = await admin_client.get("/users/login", headers=inertia_headers(users_app))
    assert second_page.status_code == 200
    assert inertia_page(second_page).clear_history is False
