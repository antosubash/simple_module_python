"""Real JWKS validation and UserInfo sub-match tests for GenericOidc (#1222)."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from users.oauth.microsoft import IdTokenError
from users.oauth.oidc import GenericOidc


def _rsa_keypair() -> tuple[rsa.RSAPrivateKey, dict]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk["kid"] = "k1"
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return private_key, jwk


def _sign(
    private_key: rsa.RSAPrivateKey,
    *,
    issuer: str,
    audience: str,
    sub: str,
    nonce: str,
) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "iss": issuer,
            "aud": audience,
            "sub": sub,
            "nonce": nonce,
            "iat": now,
            "exp": now + 600,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )


async def test_generic_oidc_real_jwks_validation_and_userinfo_sub_check(httpx_mock):
    priv, jwk = _rsa_keypair()
    other_priv, _ = _rsa_keypair()
    issuer = "https://idp.example"
    httpx_mock.add_response(
        url=f"{issuer}/.well-known/openid-configuration",
        json={
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "jwks_uri": f"{issuer}/jwks",
            "userinfo_endpoint": f"{issuer}/userinfo",
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
        },
    )
    client = GenericOidc("cid", "sec", f"{issuer}/.well-known/openid-configuration")
    assert client.token_endpoint_auth_method == "client_secret_basic"

    httpx_mock.add_response(url=f"{issuer}/jwks", json={"keys": [jwk]})

    # Invalid signature rejected by real JWKSCache.validate_jwt
    bad_sig = _sign(other_priv, issuer=issuer, audience="cid", sub="u1", nonce="n1")
    with pytest.raises(IdTokenError):
        await client.identity({"id_token": bad_sig, "access_token": "at"}, "n1")

    # Wrong audience rejected
    bad_aud = _sign(priv, issuer=issuer, audience="wrong", sub="u1", nonce="n1")
    with pytest.raises(IdTokenError):
        await client.identity({"id_token": bad_aud, "access_token": "at"}, "n1")

    # Mismatched userinfo sub must NOT supply email/profile (OIDC Core §5.3.4)
    minimal = _sign(priv, issuer=issuer, audience="cid", sub="u1", nonce="n1")
    httpx_mock.add_response(
        url=f"{issuer}/userinfo",
        json={"sub": "other-user", "email": "spoof@example.com", "email_verified": True},
    )
    ident_mismatch = await client.identity({"id_token": minimal, "access_token": "at"}, "n1")
    assert ident_mismatch.email is None

    # Exact userinfo sub match enriches missing email/name
    httpx_mock.add_response(
        url=f"{issuer}/userinfo",
        json={"sub": "u1", "email": "real@example.com", "email_verified": True, "name": "Real"},
    )
    ident_ok = await client.identity({"id_token": minimal, "access_token": "at"}, "n1")
    assert ident_ok.email == "real@example.com"
    assert ident_ok.email_verified is True
    assert ident_ok.display_name == "Real"
