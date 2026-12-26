"""Sign-out from the app and from the auth server."""

import asyncio
import hashlib
from urllib.parse import parse_qs, urlsplit

import pytest
from simple_module_core.runtime.leases import lease
from simple_module_core.user_events import UserLoggedOut

SAME_ORIGIN = {"Origin": "https://app.example.com"}
BACKCHANNEL = "/api/next_identity/auth/backchannel-logout"


@pytest.mark.parametrize("inertia", [True, False])
async def test_logout_ends_every_session(identity_app, visitor, server, sign_in, whoami, inertia):
    observed = []

    async def observe(event):
        observed.append(event)

    identity_app.state.sm.event_bus.subscribe(UserLoggedOut, observe)
    await sign_in()
    user = await whoami()
    copied = dict(visitor.cookies)
    headers = SAME_ORIGIN | ({"X-Inertia": "true"} if inertia else {})
    response = await visitor.post("/next-identity/logout", headers=headers)
    assert response.status_code == (409 if inertia else 303)
    target = urlsplit(response.headers["x-inertia-location" if inertia else "location"])
    assert target.path == "/end-session"
    back = parse_qs(target.query)["post_logout_redirect_uri"]
    assert back == ["https://app.example.com/next-identity/logged-out"]
    assert server.revoked == ["refresh-1"]
    assert await whoami() is None
    assert observed == [UserLoggedOut(user_id=user["id"], email="alice@example.com")]
    # A cookie copied before signing out is worthless too.
    for name, value in copied.items():
        visitor.cookies.set(name, value, domain="app.example.com")
    assert await whoami() is None


@pytest.mark.parametrize(
    "headers",
    [{"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://evil.example.com"}, {}],
    ids=["fetch-metadata", "origin", "neither"],
)
async def test_cross_site_logout_is_refused(visitor, sign_in, whoami, headers):
    await sign_in()
    assert (await visitor.post("/next-identity/logout", headers=headers)).status_code == 403
    assert await whoami()


async def test_auth_server_ends_the_session(visitor, server, sign_in, whoami):
    await sign_in()
    assert await whoami()
    ended = await visitor.post(BACKCHANNEL, data={"logout_token": server.logout_token()})
    assert ended.status_code == 200, ended.text
    assert await whoami() is None


async def test_ending_another_session_leaves_this_one(visitor, server, sign_in, whoami):
    await sign_in()
    token = server.logout_token(sid="sid-of-someone-else")
    assert (await visitor.post(BACKCHANNEL, data={"logout_token": token})).status_code == 200
    assert await whoami()


@pytest.mark.parametrize("forged", ["junk", "id-token", "other-client"])
async def test_forged_logout_token_is_refused(visitor, server, sign_in, whoami, forged):
    await sign_in()
    token = {
        "junk": "a.b.c",
        "id-token": server.keys.sign({"aud": "my-app", "sid": "sid-1"}),
        "other-client": server.logout_token(aud="another-app"),
    }[forged]
    assert (await visitor.post(BACKCHANNEL, data={"logout_token": token})).status_code == 400
    assert await whoami()


async def test_logout_waits_for_a_renewal_in_progress(
    identity_app, visitor, server, sign_in, whoami
):
    """A renewal finishing after sign-out would otherwise store the session again."""
    await sign_in()
    generation = hashlib.sha256(b"access-1").hexdigest()
    renewal = lease(f"next-identity-refresh:{generation}", ttl=30)
    assert await renewal.acquire()
    logout = asyncio.create_task(visitor.post("/next-identity/logout", headers=SAME_ORIGIN))
    done, _ = await asyncio.wait({logout}, timeout=0.5)
    assert not done, "sign-out went ahead while the session was being renewed"
    await renewal.release()
    assert (await logout).status_code == 303
    assert server.revoked == ["refresh-1"]
    assert await whoami() is None
