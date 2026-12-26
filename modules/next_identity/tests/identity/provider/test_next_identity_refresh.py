"""Session renewal: across workers, during outages and after refusal."""

import asyncio

import pytest
from next_identity.identity.sessions import current_session
from next_identity_server import APP_URL, CLIENT_ID, ISSUER
from nextidp import WebRequest
from nextidp.aio import Idp, MemoryStore
from starlette.requests import Request

BASE = "/api/next_identity/auth"


def _request(cookies: str) -> Request:
    return Request(
        {"type": "http", "headers": [(b"cookie", cookies.encode())], "session": {}, "state": {}}
    )


@pytest.fixture
async def workers(server):
    """Two processes' worth of SDK clients on one store, and a signed-in cookie."""
    store = MemoryStore()
    options = {
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "app_url": APP_URL,
        "secret": "s" * 32,
        "base_path": BASE,
        "env": {},
    }
    server.expires_in = 30  # inside the renewal window from the start
    pair = [Idp(store=store, **options), Idp(store=store, **options)]
    started = await pair[0].handle(WebRequest("GET", f"{APP_URL}{BASE}/login"))
    flow = started.set_cookies[0].split(";")[0]
    callback = server.authorize(dict(started.headers)["Location"])
    done = await pair[0].handle(WebRequest("GET", f"{APP_URL}{callback}", {"cookie": flow}))
    session = next(c for c in done.set_cookies if ".session=" in c).split(";")[0]
    server.expires_in = 600
    yield pair, session
    for idp in pair:
        await idp.aclose()


async def test_two_workers_refresh_once(server, workers):
    (one, two), cookie = workers
    results = await asyncio.gather(
        *(current_session(_request(cookie), idp) for idp in (one, two, one, two))
    )
    assert all(r.session is not None for r in results)
    assert server.refreshes == 1
    later = await current_session(_request(cookie), two)
    assert later.session is not None and later.session.access_token == "access-2"


async def test_the_sdk_alone_would_sign_the_user_out(server, workers):
    """Why the lease exists. If this fails, the SDK may have solved it itself."""
    (one, two), cookie = workers
    await asyncio.gather(one.refresh_if_needed(cookie), two.refresh_if_needed(cookie))
    assert server.refreshes == 2
    assert server._family_revoked


async def test_renewal_keeps_the_user_signed_in(server, sign_in, whoami, visitor):
    server.expires_in = 30
    await sign_in()
    server.expires_in = 600
    response = await visitor.get("/api/_meta/whoami")
    assert response.status_code == 200
    assert "__Host-next_identity.session" in response.headers["set-cookie"]
    assert response.headers["cache-control"] == "private, no-store"
    assert await whoami()
    assert server.refreshes == 1


async def test_outage_signs_out_and_backs_off(server, sign_in, whoami, visitor):
    server.expires_in = 0
    await sign_in()
    server.down = True
    assert await whoami() is None
    server.down = False
    server.expires_in = 600
    # The cooldown holds the next attempt back, so the server isn't hammered.
    assert await whoami() is None
    assert server.refreshes == 0
    signed_in = [k for k in visitor.cookies if k.endswith("next_identity.session")]
    assert signed_in, "an outage must not delete the session"


async def test_a_refused_refresh_ends_the_session(server, sign_in, whoami, visitor):
    server.expires_in = 0
    await sign_in()
    server._family_revoked = True
    assert await whoami() is None
    assert "__Host-next_identity.session" not in visitor.cookies


async def test_changing_the_server_ends_sessions(identity_app, sign_in, whoami):
    await sign_in()
    assert await whoami()
    state = identity_app.state.next_identity
    state.settings = state.settings.model_copy(update={"issuer": "https://new.example.com"})
    assert await whoami() is None
