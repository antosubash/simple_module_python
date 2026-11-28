"""Tests for /users/login?next= query parameter handling (#1232)."""

from __future__ import annotations

import httpx
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_test import inertia_headers, inertia_page
from starlette.responses import RedirectResponse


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


async def test_logout_clear_history_survives_redirect_from_inertia_dep_route(
    users_app, admin_client
):
    @users_app.get("/users/login/_test_bounce", response_model=None)
    async def _bounce(inertia: InertiaDep) -> RedirectResponse:
        del inertia
        return RedirectResponse("/users/login", status_code=303)

    logout_resp = await admin_client.post("/users/logout", headers={"Origin": "http://testserver"})
    assert logout_resp.status_code == 303

    # A route declaring InertiaDep that redirects must not consume the flag.
    bounce = await admin_client.get("/users/login/_test_bounce", follow_redirects=False)
    assert bounce.status_code == 303

    final_page = await admin_client.get("/users/login", headers=inertia_headers(users_app))
    assert final_page.status_code == 200
    assert inertia_page(final_page).clear_history is True


async def test_encrypt_history_gated_on_secure_browser_context(users_app, admin_client):
    # Plain HTTP on a non-loopback LAN host does not expose crypto.subtle.
    cookies = dict(admin_client.cookies)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=users_app),
        base_url="http://192.168.1.50:8000",
        cookies=cookies,
    ) as lan_client:
        lan_resp = await lan_client.get("/users/me", headers=inertia_headers(users_app))
    assert lan_resp.status_code == 200
    assert inertia_page(lan_resp).encrypt_history is False

    # Loopback and HTTPS contexts enable history encryption.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=users_app),
        base_url="https://192.168.1.50",
        cookies=cookies,
    ) as https_client:
        https_resp = await https_client.get("/users/me", headers=inertia_headers(users_app))
    assert https_resp.status_code == 200
    assert inertia_page(https_resp).encrypt_history is True
