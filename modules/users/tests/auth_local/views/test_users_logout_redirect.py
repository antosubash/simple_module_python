"""POST /users/logout redirect destination, native Inertia location, and session next tests."""

from types import SimpleNamespace

from fastapi import Request
from simple_module_core.web.redirect_safety import SESSION_NEXT_KEY
from simple_module_hosting.auth.auth_policy import login_redirect_url
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_test.web.inertia import inertia_headers
from starlette.routing import Host, Router


async def test_logout_redirects_to_login_when_host_has_no_root_route(users_app, admin_client):
    resp = await admin_client.post(
        "/users/logout", headers={"Origin": "http://testserver"}, follow_redirects=False
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/users/login"


async def test_logout_with_host_route_does_not_crash_and_deletes_cookie(users_app, admin_client):
    host_route = Host("other.example", app=Router())
    users_app.router.routes.insert(0, host_route)
    try:
        resp = await admin_client.post(
            "/users/logout", headers={"Origin": "http://testserver"}, follow_redirects=False
        )
        assert resp.status_code == 303
        assert resp.headers["location"] == "/users/login"
        assert "set-cookie" in resp.headers
    finally:
        users_app.router.routes.remove(host_route)


async def test_logout_honors_configured_logout_redirect_url(users_app, admin_client):
    previous = users_app.state.host
    users_app.state.host = SimpleNamespace(settings=HostSettings(logout_redirect_url="/bye"))
    try:
        resp = await admin_client.post(
            "/users/logout", headers={"Origin": "http://testserver"}, follow_redirects=False
        )
        assert resp.status_code == 303
        assert resp.headers["location"] == "/bye"
    finally:
        users_app.state.host = previous


async def test_inertia_logout_and_signed_in_login_use_location_for_native_targets(
    users_app, admin_client
):
    previous = users_app.state.host
    users_app.state.host = SimpleNamespace(
        settings=HostSettings(logout_redirect_url="/spa", native_link_prefixes=["/spa"])
    )
    try:
        headers = {
            **inertia_headers(users_app),
            "X-Inertia": "true",
            "Origin": "http://testserver",
        }
        login_resp = await admin_client.get(
            "/users/login?next=/spa/home", headers=headers, follow_redirects=False
        )
        assert login_resp.status_code == 409
        assert login_resp.headers["X-Inertia-Location"] == "/spa/home"

        # Dot-segment paths and Unicode destinations normalize & percent-encode safely.
        dot_resp = await admin_client.get(
            "/users/login?next=/other/../spa/home", headers=headers, follow_redirects=False
        )
        assert dot_resp.status_code == 409
        assert dot_resp.headers["X-Inertia-Location"] == "/other/../spa/home"

        unicode_resp = await admin_client.get(
            "/users/login", params={"next": "/spa/東京"}, headers=headers, follow_redirects=False
        )
        assert unicode_resp.status_code == 409
        assert unicode_resp.headers["X-Inertia-Location"] == "/spa/%E6%9D%B1%E4%BA%AC"

        logout_resp = await admin_client.post(
            "/users/logout", headers=headers, follow_redirects=False
        )
        assert logout_resp.status_code == 409
        assert logout_resp.headers["X-Inertia-Location"] == "/spa"
        assert "set-cookie" in logout_resp.headers
    finally:
        users_app.state.host = previous


async def test_inertia_logout_uses_location_for_root_frontend_route(
    users_app, admin_client, tmp_path
):
    (tmp_path / "index.html").write_text("<html>landing</html>", encoding="utf-8")
    users_app.frontend("/", directory=str(tmp_path))
    headers = {
        **inertia_headers(users_app),
        "X-Inertia": "true",
        "Origin": "http://testserver",
    }

    # Trailing slash is preserved when probing the frontend vs a non-trailing Inertia route.
    @users_app.get("/_test/report")
    async def _report() -> dict[str, bool]:
        return {"ok": True}

    trailing = await admin_client.get(
        "/users/login?next=/_test/report/", headers=headers, follow_redirects=False
    )
    assert trailing.status_code == 409
    assert trailing.headers["X-Inertia-Location"] == "/_test/report/"

    resp = await admin_client.post("/users/logout", headers=headers, follow_redirects=False)
    assert resp.status_code == 409
    assert resp.headers["X-Inertia-Location"] == "/"
    assert "set-cookie" in resp.headers


async def test_signed_in_login_session_next_precedence_and_consumption(users_app, admin_client):
    @users_app.get("/_test/seed-next")
    async def _seed_next(request: Request, target: str) -> dict[str, str]:
        request.session[SESSION_NEXT_KEY] = target
        return {"seeded": target}

    # Saved session target wins when ?next= is absent, and is consumed on first redirect.
    assert (
        await admin_client.get("/_test/seed-next?target=/users/me?from=session")
    ).status_code == 200
    first = await admin_client.get("/users/login", follow_redirects=False)
    assert first.status_code == 303
    assert first.headers["location"] == "/users/me?from=session"

    second = await admin_client.get("/users/login", follow_redirects=False)
    assert second.status_code == 303
    assert second.headers["location"] == login_redirect_url(users_app, "Users")

    # Explicit ?next= wins over a saved session target and still consumes the saved target.
    assert (
        await admin_client.get("/_test/seed-next?target=/users/me?from=session")
    ).status_code == 200
    override = await admin_client.get(
        "/users/login?next=/users/me?from=query", follow_redirects=False
    )
    assert override.status_code == 303
    assert override.headers["location"] == "/users/me?from=query"

    after_override = await admin_client.get("/users/login", follow_redirects=False)
    assert after_override.status_code == 303
    assert after_override.headers["location"] == login_redirect_url(users_app, "Users")
