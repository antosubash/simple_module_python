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
    # Plain HTTP on non-loopback hosts (including testserver) does not expose crypto.subtle.
    cookies = dict(admin_client.cookies)
    for insecure_url in ("http://192.168.1.50:8000", "http://testserver"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=users_app),
            base_url=insecure_url,
            cookies=cookies,
        ) as client:
            resp = await client.get("/users/me", headers=inertia_headers(users_app))
        assert resp.status_code == 200
        assert inertia_page(resp).encrypt_history is False

    # Loopback and HTTPS contexts enable history encryption.
    for secure_url in ("http://localhost:8000", "https://192.168.1.50"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=users_app),
            base_url=secure_url,
            cookies=cookies,
        ) as client:
            resp = await client.get("/users/me", headers=inertia_headers(users_app))
        assert resp.status_code == 200
        assert inertia_page(resp).encrypt_history is True


async def test_api_logout_also_sets_clear_history_for_browser_session(users_app, admin_client):
    profile_page = await admin_client.get("/users/me", headers=inertia_headers(users_app))
    csrf_token = inertia_page(profile_page).props["csrfToken"]
    logout_resp = await admin_client.post(
        "/api/users/auth/logout",
        headers={"Origin": "http://testserver", "X-CSRF-Token": csrf_token},
    )
    assert logout_resp.status_code in (200, 204)

    next_page = await admin_client.get("/users/login", headers=inertia_headers(users_app))
    assert next_page.status_code == 200
    assert inertia_page(next_page).clear_history is True


async def test_failed_render_does_not_consume_clear_history_flag():
    from types import SimpleNamespace

    import pytest
    from simple_module_hosting.frontend.inertia_deps import (
        SESSION_CLEAR_HISTORY_KEY,
        apply_inertia_history_policy,
    )

    session: dict[str, object] = {SESSION_CLEAR_HISTORY_KEY: True}
    request = SimpleNamespace(
        scope={"session": session},
        state=SimpleNamespace(user=None),
        url=SimpleNamespace(scheme="https", hostname="app.example"),
    )

    class _FailingInertia:
        cleared = False

        def clear_history(self) -> None:
            self.cleared = True

        def encrypt_history(self) -> None:
            pass

        async def render(self, *_args, **_kwargs):
            raise RuntimeError("template render failed")

    inertia = _FailingInertia()
    apply_inertia_history_policy(request, inertia)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="template render failed"):
        await inertia.render("Error", {})
    assert inertia.cleared is True
    assert session.get(SESSION_CLEAR_HISTORY_KEY) is True


async def test_clear_history_key_is_preserved_across_sign_in(users_app):
    from simple_module_hosting.frontend.inertia_deps import SESSION_CLEAR_HISTORY_KEY
    from simple_module_hosting.pipeline.session import sign_in_preserved_keys

    assert SESSION_CLEAR_HISTORY_KEY in sign_in_preserved_keys(users_app)


async def test_signed_in_user_visiting_login_is_redirected(users_app, admin_client):
    from simple_module_hosting.auth.auth_policy import login_redirect_url

    expected = login_redirect_url(users_app, "Users")
    resp = await admin_client.get("/users/login", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == expected

    with_next = await admin_client.get(
        "/users/login?next=/users/me?tab=security", follow_redirects=False
    )
    assert with_next.status_code == 303
    assert with_next.headers["location"] == "/users/me?tab=security"

    # Self-redirect (literal, dot-segment, or percent-encoded) or unsafe next falls back cleanly.
    for bad_next in (
        "/users/login",
        "/users/login/../login",
        "/users/%6cogin",
        "//evil.example",
    ):
        resp = await admin_client.get(f"/users/login?next={bad_next}", follow_redirects=False)
        assert resp.status_code == 303, bad_next
        assert resp.headers["location"] == expected, bad_next


async def test_signed_in_login_without_dashboard_or_root_route_lands_on_profile(
    users_app, admin_client
):
    from dataclasses import replace

    previous_sm = users_app.state.sm
    users_app.state.sm = replace(
        previous_sm,
        modules=tuple(m for m in previous_sm.modules if m.meta.name != "Dashboard"),
    )
    try:
        resp = await admin_client.get("/users/login", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/users/me"

        followed = await admin_client.get(
            "/users/login", headers=inertia_headers(users_app), follow_redirects=True
        )
        assert followed.status_code == 200
    finally:
        users_app.state.sm = previous_sm


async def test_signed_in_login_avoids_self_loop_when_host_configured_to_login(
    users_app, admin_client
):
    from types import SimpleNamespace

    from simple_module_hosting.config.host_settings import HostSettings

    previous = users_app.state.host
    users_app.state.host = SimpleNamespace(settings=HostSettings(login_redirect_url="/users/login"))
    try:
        resp = await admin_client.get("/users/login", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/users/me"
    finally:
        users_app.state.host = previous


async def test_signed_in_user_sees_recognized_oauth_error_on_login_page(users_app, admin_client):
    from simple_module_hosting.auth.auth_policy import login_redirect_url

    resp = await admin_client.get(
        "/users/login?oauth_error=signin_failed",
        headers=inertia_headers(users_app),
        follow_redirects=False,
    )
    assert resp.status_code == 200
    assert inertia_page(resp).props["oauth_error"] == "signin_failed"

    unknown = await admin_client.get(
        "/users/login?oauth_error=not_a_real_code", follow_redirects=False
    )
    assert unknown.status_code == 303
    assert unknown.headers["location"] == login_redirect_url(users_app, "Users")


async def test_login_next_query_enforces_exact_1024_json_byte_boundary(users_app, anon_client):
    # JSON string adds 2 bytes for surrounding quotes: 1022 ASCII chars -> 1024 bytes (accepted).
    exact_1024 = "/" + "a" * 1021
    resp_ok = await anon_client.get(
        f"/users/login?next={exact_1024}", headers=inertia_headers(users_app)
    )
    assert inertia_page(resp_ok).props["login_redirect_url"] == exact_1024

    # 1023 ASCII chars -> 1025 JSON bytes (rejected).
    over_1025 = "/" + "a" * 1022
    resp_over = await anon_client.get(
        f"/users/login?next={over_1025}", headers=inertia_headers(users_app)
    )
    assert inertia_page(resp_over).props["login_redirect_url"] != over_1025

    # Escaped quotes double in JSON size: raw 600 chars -> 1200+ JSON bytes (rejected).
    escaped_over = "/" + '"' * 600
    resp_escaped = await anon_client.get(
        "/users/login", params={"next": escaped_over}, headers=inertia_headers(users_app)
    )
    assert inertia_page(resp_escaped).props["login_redirect_url"] != escaped_over
