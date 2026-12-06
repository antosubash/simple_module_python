"""Opt-in strict Entra membership follows the generic OIDC guest gate (#1382)."""

import pytest
from pydantic import ValidationError
from simple_module_test import OidcTestIssuer
from users.core.settings import UsersSettings
from users.oauth.builtins import build_builtin
from users.oauth.microsoft import IdTokenError
from users.oauth.oidc_retry import OidcDiscovery

_TENANT = "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b"
_ENTRA = f"https://login.microsoftonline.com/{_TENANT}/v2.0"
_LOGIN = {"verifier": "verifier", "nonce": "nonce"}


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize(
    "issuer,require_member,pinned,claims,refused",
    [
        (_ENTRA, False, True, {}, False),
        (_ENTRA, True, True, {}, True),
        (_ENTRA, True, True, {"acct": 0}, False),
        (_ENTRA, True, True, {"acct": "0"}, False),
        (_ENTRA, True, True, {"acct": 1}, True),
        (_ENTRA, True, True, {"acct": "1"}, True),
        (_ENTRA, True, True, {"acct": None}, True),
        (_ENTRA, True, True, {"acct": False}, True),
        (_ENTRA, True, True, {"acct": 0.0}, True),
        (_ENTRA, True, True, {"acct": 0, "idp": "foreign"}, True),
        # Strict mode without a pinned Entra issuer fails validation (#1402);
        # settings built without it still fail closed at sign-in.
        (_ENTRA, True, False, {}, True),
        ("https://idp.example", True, True, {}, False),
        ("https://idp.example", True, True, {"acct": 1}, False),
    ],
)
async def test_oidc_entra_member_claim_policy(
    httpx_mock, retry, issuer, require_member, pinned, claims, refused
):
    idp = OidcTestIssuer(issuer)
    if retry:
        httpx_mock.add_response(url=idp.discovery_url, status_code=503)
    httpx_mock.add_response(url=idp.discovery_url, json=idp.discovery())
    httpx_mock.add_response(url=idp.jwks_url, json=idp.jwks())
    fields = {
        "oauth_oidc_client_id": "client",
        "oauth_oidc_client_secret": "secret",
        "oauth_oidc_discovery_url": idp.discovery_url,
        "oauth_oidc_allowed_issuers": [issuer] if pinned else [],
        "oauth_oidc_entra_require_member_claim": require_member,
    }
    if require_member and not (pinned and issuer == _ENTRA):
        with pytest.raises(ValidationError):
            UsersSettings(**fields)
        settings = UsersSettings.model_construct(**fields)
    else:
        settings = UsersSettings(**fields)
    provider = build_builtin("oidc", settings)
    assert provider is not None
    # Recovery must use the policy captured at construction, not later settings edits.
    settings.oauth_oidc_entra_require_member_claim = not require_member
    if retry:
        assert isinstance(provider.client, OidcDiscovery)
        provider.client._next_attempt = 0
    token = {
        "id_token": idp.sign(
            {
                "iss": issuer,
                "aud": "client",
                "sub": "subject",
                "nonce": "nonce",
                "tid": _TENANT,
                "email": "staff@example.com",
                "email_verified": True,
                **claims,
            }
        )
    }
    if refused:
        with pytest.raises(IdTokenError, match="guest"):
            await provider.get_identity(token, _LOGIN)
    else:
        identity = await provider.get_identity(token, _LOGIN)
        assert (identity.email, identity.email_verified) == ("staff@example.com", True)


@pytest.mark.parametrize(
    "issuers",
    [
        [],
        ["https://idp.example"],
        ["https://login.microsoftonline.com/common/v2.0"],
        ["https://login.microsoftonline.com/organizations/v2.0"],
    ],
)
def test_strict_member_claim_requires_a_pinned_entra_tenant(issuers):
    with pytest.raises(ValidationError) as exc:
        UsersSettings(
            oauth_oidc_allowed_issuers=issuers,
            oauth_oidc_entra_require_member_claim=True,
        )
    # Cross-field errors must reach the settings form's field-level error display.
    assert exc.value.errors()[0]["loc"] == ("oauth_oidc_entra_require_member_claim",)


def test_strict_member_claim_accepts_a_pinned_entra_tenant_among_others():
    settings = UsersSettings(
        oauth_oidc_allowed_issuers=["https://idp.example", _ENTRA],
        oauth_oidc_entra_require_member_claim=True,
    )
    assert settings.oauth_oidc_entra_require_member_claim is True


def test_invalid_stored_strict_mode_is_dropped_with_a_warning(caplog):
    from simple_module_core.settings.stored_settings import construct_leniently

    settings = construct_leniently(
        UsersSettings,
        {"oauth_oidc_entra_require_member_claim": True, "oauth_oidc_allowed_issuers": []},
    )
    assert settings.oauth_oidc_entra_require_member_claim is False
    assert "oauth_oidc_entra_require_member_claim" in caplog.text
