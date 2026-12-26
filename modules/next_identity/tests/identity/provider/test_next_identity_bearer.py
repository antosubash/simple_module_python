"""Access tokens on the API."""

import pytest


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_access_token_identifies_the_person(server, whoami):
    user = await whoami(**_bearer(server.access_token()))
    assert user["auth_kind"] == "bearer"
    assert user["roles"] == ["user"]


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "https://other.example.com"},
        {"exp": 1},
        {"iss": "https://evil.example.com"},
        {"client_id": "someone-else"},
        {"client_id": None},
        {"sub": "my-app"},
    ],
    ids=["audience", "expired", "issuer", "client", "no-client", "service"],
)
async def test_other_tokens_are_refused(server, whoami, claims):
    assert await whoami(**_bearer(server.access_token(**claims))) is None


async def test_id_token_is_not_an_access_token(server, whoami):
    token = server.keys.sign({"aud": "https://api.example.com", "sub": "u", "client_id": "my-app"})
    assert await whoami(**_bearer(token)) is None


async def test_opaque_token_never_reaches_the_auth_server(httpx_mock, whoami):
    assert await whoami(**_bearer("junk")) is None
    assert not [r for r in httpx_mock.get_requests() if r.method == "POST"]


@pytest.mark.parametrize("identity_app", [{"api_audience": ""}], indirect=True, ids=["off"])
async def test_bearer_is_off_without_an_audience(server, whoami):
    assert await whoami(**_bearer(server.access_token())) is None


async def test_bad_bearer_does_not_fall_back_to_the_cookie(server, sign_in, whoami):
    await sign_in()
    assert await whoami(**_bearer("junk")) is None
