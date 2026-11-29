"""Tests for GenericOidc PKCE, nonce, ID-token validation, issuer-scoped linking and
oauth_oidc_associate_by_email (#1222).
"""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select
from sqlmodel import col
from users.contracts import ensure_oauth_user
from users.core.settings import UsersSettings
from users.models import OAuthAccount, User
from users.oauth.builtins import build_builtin
from users.oauth.microsoft import IdTokenError
from users.oauth.oidc import GenericOidc
from users.oauth.providers import OAuthProvider


def _rsa_keypair() -> tuple[rsa.RSAPrivateKey, dict]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk["kid"] = "k1"
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return private_key, jwk


def _sign_id_token(
    private_key: rsa.RSAPrivateKey,
    *,
    issuer: str,
    audience: str,
    sub: str,
    nonce: str,
    email: str | None = None,
    email_verified: bool | None = None,
    name: str | None = None,
    preferred_username: str | None = None,
) -> str:
    now = int(time.time())
    payload: dict[str, object] = {
        "iss": issuer,
        "aud": audience,
        "sub": sub,
        "nonce": nonce,
        "iat": now,
        "exp": now + 600,
    }
    if email is not None:
        payload["email"] = email
    if email_verified is not None:
        payload["email_verified"] = email_verified
    if name is not None:
        payload["name"] = name
    if preferred_username is not None:
        payload["preferred_username"] = preferred_username
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "k1"})


def _make_generic_oidc(
    monkeypatch,
    *,
    issuer: str,
    client_id: str = "cid",
    jwk: dict,
) -> GenericOidc:
    doc = {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "jwks_uri": f"{issuer}/jwks",
    }
    monkeypatch.setattr("users.oauth.oidc._fetch_discovery", lambda _url: doc)
    client = GenericOidc(client_id, "secret", f"{issuer}/.well-known/openid-configuration")

    async def _fake_jwks_get_key(_kid: str):
        return RSAAlgorithm.from_jwk(jwk)

    async def _fake_validate(token: str):
        return jwt.decode(
            token,
            RSAAlgorithm.from_jwk(jwk),
            algorithms=["RS256"],
            audience=client_id,
            issuer=issuer,
        )

    monkeypatch.setattr(client._jwks, "validate_jwt", _fake_validate)
    return client


async def test_generic_oidc_sends_s256_pkce_and_nonce(monkeypatch):
    _, jwk = _rsa_keypair()
    client = _make_generic_oidc(monkeypatch, issuer="https://idp.example", jwk=jwk)
    provider = OAuthProvider("oidc", "OIDC", client)
    assert provider.uses_pkce is True

    url = await provider.authorization_url(
        "https://app.example/api/users/auth/oidc/callback",
        "state-123",
        {"verifier": "verifier-xyz", "nonce": "nonce-abc"},
    )
    qs = parse_qs(urlsplit(url).query)
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["code_challenge"]
    assert qs["nonce"] == ["nonce-abc"]


async def test_generic_oidc_validates_id_token_and_nonce(monkeypatch):
    priv, jwk = _rsa_keypair()
    client = _make_generic_oidc(monkeypatch, issuer="https://idp.example", jwk=jwk)
    id_token = _sign_id_token(
        priv,
        issuer="https://idp.example",
        audience="cid",
        sub="sub-42",
        nonce="n-1",
        email="Alice@Example.com",
        email_verified=True,
        name="Alice",
        preferred_username="alice",
    )

    ident = await client.identity({"id_token": id_token, "access_token": "at"}, "n-1")
    assert ident.account_id == "sub-42"
    assert ident.issuer == "https://idp.example"
    assert ident.subject == "sub-42"
    assert ident.email == "Alice@Example.com"
    assert ident.email_verified is True
    assert ident.display_name == "Alice"
    assert ident.username == "alice"

    with pytest.raises(IdTokenError, match="nonce"):
        await client.identity({"id_token": id_token, "access_token": "at"}, "wrong-nonce")


async def test_oidc_issuer_scoped_linking_separates_same_sub_across_issuers(
    users_app, anon_client, monkeypatch
):
    priv_a, jwk_a = _rsa_keypair()
    priv_b, jwk_b = _rsa_keypair()
    async with users_app.state.sm.db.session_factory() as session:
        uid_a = await ensure_oauth_user(
            session,
            "oidc",
            "shared-sub",
            issuer="https://idp-a.example",
            email="alice@idp-a.example",
            full_name="Alice A",
        )
        uid_b = await ensure_oauth_user(
            session,
            "oidc",
            "shared-sub",
            issuer="https://idp-b.example",
            email="bob@idp-b.example",
            full_name="Bob B",
        )
        await session.commit()
    assert uid_a != uid_b

    # Sign in from issuer B with sub="shared-sub" must attach to Bob B, never Alice A.
    client_b = _make_generic_oidc(monkeypatch, issuer="https://idp-b.example", jwk=jwk_b)
    id_token_b = _sign_id_token(
        priv_b,
        issuer="https://idp-b.example",
        audience="cid",
        sub="shared-sub",
        nonce="placeholder",
        email="bob@idp-b.example",
        email_verified=True,
    )

    async def _exchange(code, callback, code_verifier=None):
        assert code_verifier
        return {"access_token": "tok-b", "id_token": id_token_b}

    monkeypatch.setattr(client_b, "get_access_token", _exchange)

    orig_identity = client_b.identity

    async def _identity_with_nonce(token, nonce, **kw):
        tok = _sign_id_token(
            priv_b,
            issuer="https://idp-b.example",
            audience="cid",
            sub="shared-sub",
            nonce=nonce or "",
            email="bob@idp-b.example",
            email_verified=True,
        )
        return await orig_identity({**token, "id_token": tok}, nonce, **kw)

    monkeypatch.setattr(client_b, "identity", _identity_with_nonce)
    users_app.state.users.oauth_clients["oidc"] = OAuthProvider("oidc", "OIDC", client_b)

    login_resp = await anon_client.get("/api/users/auth/oidc/login", follow_redirects=False)
    assert login_resp.status_code == 302
    state = parse_qs(urlsplit(login_resp.headers["location"]).query)["state"][0]

    cb = await anon_client.get(
        f"/api/users/auth/oidc/callback?code=c1&state={state}", follow_redirects=False
    )
    assert cb.status_code == 303
    me = await anon_client.get("/api/users/me")
    assert me.status_code == 200
    assert me.json()["id"] == str(uid_b)
    del priv_a, jwk_a


async def test_oidc_associate_by_email_false_refuses_email_takeover(
    users_app, anon_client, monkeypatch
):
    async with users_app.state.sm.db.session_factory() as session:
        local = User(email="victim@example.com", is_verified=True, is_active=True)
        session.add(local)
        await session.commit()
        local_id = local.id

    priv, jwk = _rsa_keypair()
    client = _make_generic_oidc(monkeypatch, issuer="https://idp.example", jwk=jwk)

    async def _exchange(code, callback, code_verifier=None):
        return {"access_token": "tok"}

    orig_identity = client.identity

    async def _identity(token, nonce, **kw):
        tok = _sign_id_token(
            priv,
            issuer="https://idp.example",
            audience="cid",
            sub="new-sub",
            nonce=nonce or "",
            email="victim@example.com",
            email_verified=True,
        )
        return await orig_identity({**token, "id_token": tok}, nonce, **kw)

    monkeypatch.setattr(client, "get_access_token", _exchange)
    monkeypatch.setattr(client, "identity", _identity)
    users_app.state.users.oauth_clients["oidc"] = OAuthProvider(
        "oidc", "OIDC", client, associate_by_email=False
    )

    login_resp = await anon_client.get("/api/users/auth/oidc/login", follow_redirects=False)
    state = parse_qs(urlsplit(login_resp.headers["location"]).query)["state"][0]

    cb = await anon_client.get(
        f"/api/users/auth/oidc/callback?code=c1&state={state}", follow_redirects=False
    )
    assert cb.status_code == 403
    assert cb.json()["detail"] == "OAUTH_USER_ALREADY_EXISTS"
    async with users_app.state.sm.db.session_factory() as session:
        links = (
            (
                await session.execute(
                    select(OAuthAccount).where(col(OAuthAccount.user_id) == local_id)
                )
            )
            .scalars()
            .all()
        )
    assert links == []


def test_builtin_oidc_wires_associate_by_email_setting(monkeypatch):
    doc = {
        "issuer": "https://idp.example",
        "authorization_endpoint": "https://idp.example/authorize",
        "token_endpoint": "https://idp.example/token",
        "jwks_uri": "https://idp.example/jwks",
    }
    monkeypatch.setattr("users.oauth.oidc._fetch_discovery", lambda _url: doc)
    settings = UsersSettings(
        oauth_oidc_client_id="cid",
        oauth_oidc_client_secret="sec",
        oauth_oidc_discovery_url="https://idp.example/.well-known/openid-configuration",
        oauth_oidc_associate_by_email=False,
    )
    provider = build_builtin("oidc", settings)
    assert provider is not None
    assert provider.uses_pkce is True
    assert provider.associate_by_email is False
