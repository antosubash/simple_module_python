"""The visitor's sign-in, from a protected page and back."""

from urllib.parse import parse_qs, urlsplit

import pytest

INERTIA = {"X-Inertia": "true", "X-Inertia-Version": "1.0"}


async def test_sign_in_returns_to_the_page_that_asked(visitor, server, sign_in):
    asked = await visitor.get("/admin/audit-log/?page=2")
    assert asked.status_code == 302
    assert asked.headers["location"] == "/next-identity/login"
    done = await sign_in()
    assert done.status_code == 302
    assert done.headers["location"] == "https://app.example.com/admin/audit-log/?page=2"


async def test_authorization_request(visitor):
    org = "3f1c9b9e-0d5e-4b8a-9b7e-1c2d3e4f5a6b"
    started = await visitor.get(
        "/api/next_identity/auth/login",
        params={
            "ui_locales": "de",
            "scope": "evil",
            "login_hint": "x@sso.evil",
            "organization": org,
        },
    )
    query = parse_qs(urlsplit(started.headers["location"]).query)
    assert query["redirect_uri"] == ["https://app.example.com/api/next_identity/auth/callback"]
    assert query["scope"] == ["openid profile email offline_access"]
    assert query["ui_locales"] == ["de"]
    # A public link must not route anyone through another organization's sign-in.
    assert "login_hint" not in query
    assert "organization" not in query


async def test_forged_state_is_refused(visitor, server, whoami):
    started = await visitor.get("/api/next_identity/auth/login")
    callback = server.authorize(started.headers["location"])
    forged = callback.split("&state=")[0] + "&state=forged"
    refused = await visitor.get(forged)
    assert refused.headers["location"].endswith("/next-identity/login?error=state_mismatch")
    assert await whoami() is None


async def test_callback_in_another_browser_is_refused(visitor, server, whoami):
    started = await visitor.get("/api/next_identity/auth/login")
    callback = server.authorize(started.headers["location"])
    visitor.cookies.clear()
    refused = await visitor.get(callback)
    assert refused.headers["location"].endswith("?error=expired")
    assert await whoami() is None


@pytest.mark.parametrize(
    ("error", "shown"), [("access_denied", "access_denied"), ("<script>", None)]
)
async def test_login_page_shows_known_errors_only(visitor, error, shown):
    page = await visitor.get("/next-identity/login", params={"error": error}, headers=INERTIA)
    assert page.json()["component"] == "NextIdentity/Login"
    assert page.json()["props"]["error"] == shown


async def test_signed_in_visitor_skips_the_login_page(visitor, sign_in):
    await sign_in()
    page = await visitor.get("/next-identity/login?error=expired")
    assert page.status_code == 303
    assert page.headers["location"] == "/dashboard/"


async def test_another_person_gets_a_new_framework_session(visitor, server, sign_in, whoami):
    await sign_in()
    first = await whoami()
    first_csrf = (await visitor.get("/dashboard/", headers=INERTIA)).json()["props"]["csrfToken"]
    server.claims.update(sub="user-2", email="bob@example.com", name="Bob", sid="sid-2")
    await sign_in()
    second = await whoami()
    assert second["email"] == "bob@example.com"
    assert second["id"] != first["id"]
    second_csrf = (await visitor.get("/dashboard/", headers=INERTIA)).json()["props"]["csrfToken"]
    assert first_csrf and second_csrf and first_csrf != second_csrf


async def test_signing_in_again_during_a_renewal_keeps_the_new_session(server, sign_in, whoami):
    server.expires_in = 30  # every request renews, the second callback included
    await sign_in()
    await sign_in()
    server.expires_in = 600
    assert await whoami()
