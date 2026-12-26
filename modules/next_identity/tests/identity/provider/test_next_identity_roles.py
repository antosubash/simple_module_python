"""Who becomes an administrator."""

import pytest


async def test_verified_listed_email_is_admin(sign_in, whoami):
    await sign_in()
    user = await whoami()
    assert user["email"] == "alice@example.com"
    assert user["auth_kind"] == "session"
    assert user["roles"] == ["user", "admin"]


@pytest.mark.parametrize(
    "claims",
    [
        {"email_verified": False},
        {"email_verified": None},
        {"email_verified": "true"},
        {"email": "mallory@example.com"},
        {"email": None},
        {"email": "alice@ex\u00e1mple.com"},
        {"email": "alice@ex\u0430mple.com"},
    ],
    ids=["unverified", "no-claim", "string-claim", "not-listed", "no-email", "accent", "cyrillic"],
)
async def test_anyone_else_is_an_ordinary_user(server, sign_in, whoami, claims):
    server.claims.update(claims)
    await sign_in()
    assert (await whoami())["roles"] == ["user"]


async def test_removing_an_admin_applies_to_open_sessions(identity_app, sign_in, whoami):
    await sign_in()
    assert "admin" in (await whoami())["roles"]
    state = identity_app.state.next_identity
    state.settings = state.settings.model_copy(update={"admin_emails": []})
    assert (await whoami())["roles"] == ["user"]


@pytest.mark.parametrize(
    "identity_app", [{"default_roles": ["user", "tenant:owner"]}], indirect=True, ids=["tenant"]
)
async def test_tenant_roles_are_never_granted(sign_in, whoami):
    await sign_in()
    assert "tenant:owner" not in (await whoami())["roles"]


async def test_the_same_person_keeps_their_id(visitor, sign_in, whoami):
    await sign_in()
    first = await whoami()
    visitor.cookies.clear()
    await sign_in()
    assert (await whoami())["id"] == first["id"]
