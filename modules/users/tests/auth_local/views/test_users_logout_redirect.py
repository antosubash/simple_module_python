"""POST /users/logout redirect destination and Host-route safety tests."""

from __future__ import annotations

from types import SimpleNamespace

from simple_module_hosting.config.host_settings import HostSettings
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
