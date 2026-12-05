"""Issuer restrictions and explicit email trust use validated ID tokens (#1370)."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pydantic import ValidationError
from simple_module_core.settings.stored_settings import construct_leniently
from users.core.settings import UsersSettings
from users.oauth.builtins import build_builtin
from users.oauth.microsoft import IdTokenError
from users.oauth.oidc_retry import OidcDiscovery

_TENANT = "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b"
_ISSUER = "https://idp.example"
_ENTRA = f"https://login.microsoftonline.com/{_TENANT}/v2.0"
_ENTRA_ISSUERS = [
    _ENTRA,
    f"https://sts.windows.net/{_TENANT}/",
    f"https://login.microsoftonline.us/{_TENANT}/v2.0",
    f"https://login.chinacloudapi.cn/{_TENANT}/v2.0",
    f"https://login.partner.microsoftonline.cn/{_TENANT}/v2.0",
]
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_LOGIN = {"verifier": "verifier", "nonce": "nonce"}


def _token(issuer=_ISSUER, *, key=_KEY, **claims):
    now = int(time.time())
    return {
        "id_token": jwt.encode(
            {
                "iss": issuer,
                "aud": "client",
                "sub": "subject",
                "iat": now,
                "exp": now + 300,
                "nonce": "nonce",
                "email": "staff@example.com",
                "tid": _TENANT,
                **claims,
            },
            key,
            algorithm="RS256",
            headers={"kid": "key"},
        )
    }


def _provider(httpx_mock, issuer=_ISSUER, *, retry=False, **settings):
    discovery_url = f"{issuer}/.well-known/openid-configuration"
    if retry:
        httpx_mock.add_response(url=discovery_url, status_code=503)
    httpx_mock.add_response(
        url=discovery_url,
        json={
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "jwks_uri": f"{issuer}/keys",
        },
    )
    jwk = RSAAlgorithm.to_jwk(_KEY.public_key(), as_dict=True)
    jwk["kid"] = "key"
    httpx_mock.add_response(url=f"{issuer}/keys", json={"keys": [jwk]})
    provider = build_builtin(
        "oidc",
        UsersSettings(
            oauth_oidc_client_id="client",
            oauth_oidc_client_secret="secret",
            oauth_oidc_discovery_url=discovery_url,
            **settings,
        ),
    )
    assert provider is not None
    if retry:
        assert isinstance(provider.client, OidcDiscovery)
        provider.client._next_attempt = 0
    return provider


@pytest.mark.parametrize(
    "id_email,id_verified,profile_verified",
    [(None, False, None), ("staff@example.com", None, False)],
)
@pytest.mark.parametrize("profile_email", ["staff@example.com", "STAFF@example.com"])
async def test_userinfo_cannot_erase_or_hide_an_explicit_email_denial(
    httpx_mock, id_email, id_verified, profile_verified, profile_email
):
    provider = _provider(
        httpx_mock, oauth_oidc_allowed_issuers=[_ISSUER], oauth_oidc_trust_email_from_issuer=True
    )
    provider.client.userinfo_endpoint = f"{_ISSUER}/userinfo"
    httpx_mock.add_response(
        url=f"{_ISSUER}/userinfo",
        json={"sub": "subject", "email": profile_email, "email_verified": profile_verified},
    )
    token = {**_token(email=id_email, email_verified=id_verified), "access_token": "access"}
    identity = await provider.get_identity(token, _LOGIN)
    assert identity.email_verified is False


@pytest.mark.parametrize("retry", [False, True])
async def test_allowlisted_issuer_proves_email_after_discovery_or_recovery(httpx_mock, retry):
    provider = _provider(
        httpx_mock,
        retry=retry,
        oauth_oidc_allowed_issuers=[_ISSUER],
        oauth_oidc_trust_email_from_issuer=True,
    )
    identity = await provider.get_identity(_token(), _LOGIN)
    assert (identity.account_id, identity.issuer) == ("subject", _ISSUER)
    assert (identity.email, identity.email_verified) == ("staff@example.com", True)


@pytest.mark.parametrize("retry", [False, True])
async def test_non_allowlisted_issuer_is_refused_even_with_verified_email(httpx_mock, retry):
    provider = _provider(
        httpx_mock,
        retry=retry,
        oauth_oidc_allowed_issuers=["https://other.example"],
    )
    with pytest.raises(IdTokenError, match="issuer"):
        await provider.get_identity(_token(email_verified=True), _LOGIN)


@pytest.mark.parametrize(
    "allowed, domains, claims, verified",
    [
        ([], {}, {}, False),
        ([], {}, {"email_verified": True}, True),
        ([], {"oidc": ["example.com"]}, {}, True),
        ([_ISSUER], {}, {}, False),
        ([_ISSUER], {}, {"email_verified": True}, True),
    ],
)
async def test_defaults_preserve_email_and_domain_policy(
    httpx_mock, allowed, domains, claims, verified
):
    provider = _provider(
        httpx_mock,
        oauth_oidc_allowed_issuers=allowed,
        oauth_trusted_email_domains=domains,
    )
    identity = await provider.get_identity(_token(**claims), _LOGIN)
    assert identity.email_verified is verified


@pytest.mark.parametrize("claims", [{"email_verified": False}, {"email": None}])
async def test_issuer_trust_does_not_override_explicit_denial_or_invent_email(httpx_mock, claims):
    provider = _provider(
        httpx_mock,
        oauth_oidc_allowed_issuers=[_ISSUER],
        oauth_oidc_trust_email_from_issuer=True,
    )
    assert not (await provider.get_identity(_token(**claims), _LOGIN)).email_verified


@pytest.mark.parametrize(
    "issuer",
    [
        None,
        "https://login.microsoftonline.com/common/v2.0",
        "https://login.microsoftonline.com/ORGANIZATIONS/v2.0",
        "https://login.microsoftonline.com/consumers/v2.0",
        "https://login.microsoftonline.com/{tenantid}/v2.0",
        "https://sts.windows.net/common/",
        "https://sts.windows.net/{tenantid}/",
        "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/v2.0",
        "https://login.microsoftonline.com/corp.example/v2.0",
        "https://login.microsoftonline.us/common/v2.0",
        "https://login.chinacloudapi.cn/common/v2.0",
        "https://login.partner.microsoftonline.cn/common/v2.0",
    ],
)
def test_email_trust_requires_explicit_single_tenant_issuers(issuer):
    with pytest.raises(ValidationError) as exc:
        UsersSettings(
            oauth_oidc_allowed_issuers=[_ISSUER, issuer] if issuer else [],
            oauth_oidc_trust_email_from_issuer=True,
        )
    # Cross-field errors must reach the settings form's field-level error display.
    assert exc.value.errors()[0]["loc"][0] in {
        "oauth_oidc_trust_email_from_issuer",
        "oauth_oidc_allowed_issuers",
    }


def test_invalid_stored_trust_disables_email_trust_without_dropping_issuer_restriction():
    settings = construct_leniently(
        UsersSettings,
        {
            "oauth_oidc_allowed_issuers": ["https://login.microsoftonline.com/common/v2.0"],
            "oauth_oidc_trust_email_from_issuer": True,
        },
    )
    assert settings.oauth_oidc_allowed_issuers == ["https://login.microsoftonline.com/common/v2.0"]
    assert settings.oauth_oidc_trust_email_from_issuer is False


@pytest.mark.parametrize(
    "issuer",
    [
        "",
        "not-a-url",
        "https://idp.example?x=1",
        "https://u:p@idp.example",
        "https://idp.example/#x",
    ],
)
def test_issuer_list_rejects_invalid_urls(issuer):
    with pytest.raises(ValidationError):
        UsersSettings(oauth_oidc_allowed_issuers=[issuer])


@pytest.mark.parametrize("issuer", _ENTRA_ISSUERS)
@pytest.mark.parametrize(
    "claims",
    [
        {"acct": 1},
        {"acct": "1"},
        {"upn": "staff_example.com#EXT#@tenant.onmicrosoft.com"},
        {"preferred_username": "staff_example.com#ext#@tenant.onmicrosoft.com"},
        {"idp": "https://sts.windows.net/another-tenant/"},
    ],
)
async def test_entra_guests_are_refused_once_issuers_are_pinned(httpx_mock, issuer, claims):
    provider = _provider(httpx_mock, issuer, oauth_oidc_allowed_issuers=[issuer])
    with pytest.raises(IdTokenError, match="guest"):
        await provider.get_identity(_token(issuer, email_verified=True, **claims), _LOGIN)


@pytest.mark.parametrize("issuer", [_ENTRA, f"https://sts.windows.net/{_TENANT}/"])
@pytest.mark.parametrize("verified", [False, True])
async def test_entra_guests_still_sign_in_without_issuer_policy(httpx_mock, issuer, verified):
    # Default settings keep pre-#1370 behaviour for existing deployments.
    provider = _provider(httpx_mock, issuer)
    identity = await provider.get_identity(_token(issuer, email_verified=verified, acct=1), _LOGIN)
    assert identity.email_verified is verified


@pytest.mark.parametrize("issuer", _ENTRA_ISSUERS)
async def test_entra_tid_must_match_issuer(httpx_mock, issuer):
    provider = _provider(httpx_mock, issuer, oauth_oidc_allowed_issuers=[issuer])
    with pytest.raises(IdTokenError, match="tenant"):
        await provider.get_identity(_token(issuer, tid="another-tenant"), _LOGIN)


@pytest.mark.parametrize(
    "claims",
    [
        {"key": _OTHER_KEY},
        {"aud": "another-client"},
        {"iss": "https://another.example"},
        {"exp": 1},
        {"nonce": "another-nonce"},
    ],
    ids=["signature", "audience", "issuer", "expiry", "nonce"],
)
async def test_allowlist_never_bypasses_token_validation(httpx_mock, claims):
    provider = _provider(
        httpx_mock,
        oauth_oidc_allowed_issuers=[_ISSUER],
        oauth_oidc_trust_email_from_issuer=True,
    )
    with pytest.raises(IdTokenError):
        await provider.get_identity(_token(**claims), _LOGIN)


@pytest.mark.parametrize("issuer", _ENTRA_ISSUERS)
@pytest.mark.parametrize(
    ("claims", "verified"),
    [
        # The editable ``email`` attribute alone proves nothing (nOAuth).
        ({"preferred_username": "other@example.com"}, False),
        ({}, False),
        ({"xms_edov": False}, False),
        # Entra marks the email's domain as verified.
        ({"xms_edov": True}, True),
        # The sign-in name matches the email.
        ({"upn": "STAFF@example.com"}, True),
        ({"upn": "other@example.com", "preferred_username": "STAFF@example.com"}, True),
        ({"upn": 42, "preferred_username": "STAFF@example.com"}, True),
    ],
)
async def test_entra_issuer_trust_vouches_only_for_proven_addresses(
    httpx_mock, issuer, claims, verified
):
    provider = _provider(
        httpx_mock,
        issuer,
        oauth_oidc_allowed_issuers=[issuer],
        oauth_oidc_trust_email_from_issuer=True,
    )
    identity = await provider.get_identity(_token(issuer, acct=0, idp=issuer, **claims), _LOGIN)
    assert identity.email == "staff@example.com"
    assert identity.email_verified is verified
