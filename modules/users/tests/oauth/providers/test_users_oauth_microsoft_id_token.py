"""Microsoft sign-in validates the ID token itself (#876)."""

from __future__ import annotations

import pytest
from _users_microsoft_support import CLIENT_ID, OID, TENANT, FakeMicrosoft, id_claims, sign
from cryptography.hazmat.primitives.asymmetric import rsa
from users.core.oauth_settings import MICROSOFT_CONSUMERS_TENANT
from users.oauth.microsoft import IdTokenError, graph_account_id
from users.oauth.oidc import GenericOidc

_NONCE = "login-nonce"
_OTHER_TENANT = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
_CONSUMERS = str(MICROSOFT_CONSUMERS_TENANT)


async def _identity(client: FakeMicrosoft, token: str, *, trust: bool = False):
    return await client.identity({"id_token": token}, _NONCE, trust_email=trust)


async def test_a_valid_token_gives_the_graph_compatible_identity():
    token = sign(id_claims(nonce=_NONCE))
    identity = await _identity(FakeMicrosoft(), token)
    assert (identity.account_id, identity.email, identity.email_verified) == (
        OID,
        "jane@corp.com",
        False,
    )
    assert identity.subject == "pairwise-sub"
    assert identity.extra == {"oid": OID, "tid": TENANT}


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-client"},
        {"iss": "https://login.microsoftonline.com/elsewhere/v2.0"},
        {"nonce": "replayed"},
        {"nonce": None},
        {"exp": 1, "iat": 0},
        {"oid": None},
        {"oid": "not-a-guid"},
        {"tid": None},
        {"azp": "another-client"},
    ],
    ids=["aud", "iss", "nonce", "no-nonce", "expired", "no-oid", "bad-oid", "no-tid", "azp"],
)
async def test_a_bad_token_is_refused(claims):
    token = sign(id_claims(**{"nonce": _NONCE, **claims}))
    with pytest.raises(IdTokenError):
        await _identity(FakeMicrosoft(), token)


async def test_a_token_signed_by_another_key_is_refused():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(IdTokenError):
        await _identity(FakeMicrosoft(), sign(id_claims(nonce=_NONCE), key=other))


@pytest.mark.parametrize("token", [None, "", "not.a.jwt"])
async def test_a_missing_or_garbled_token_is_refused(token):
    with pytest.raises(IdTokenError):
        await FakeMicrosoft().identity({"id_token": token}, _NONCE, trust_email=False)


async def test_a_login_without_a_nonce_is_refused():
    with pytest.raises(IdTokenError):
        await FakeMicrosoft().identity({"id_token": sign(id_claims())}, None, trust_email=False)


async def test_a_pinned_tenant_refuses_another_tenant():
    token = sign(id_claims(_OTHER_TENANT, nonce=_NONCE))
    with pytest.raises(IdTokenError):
        await _identity(FakeMicrosoft(TENANT), token)


@pytest.mark.parametrize(
    "tenant, tid, accepted",
    [
        ("common", _OTHER_TENANT, True),
        ("common", _CONSUMERS, True),
        ("organizations", _OTHER_TENANT, True),
        ("organizations", _CONSUMERS, False),
        ("consumers", _CONSUMERS, True),
        ("consumers", _OTHER_TENANT, False),
    ],
)
async def test_multi_tenant_segments_validate_the_tokens_own_issuer(tenant, tid, accepted):
    token = sign(id_claims(tid, nonce=_NONCE))
    if accepted:
        assert (await _identity(FakeMicrosoft(tenant), token)).account_id == OID
    else:
        with pytest.raises(IdTokenError):
            await _identity(FakeMicrosoft(tenant), token)


async def test_the_signed_tid_must_match_the_issuer():
    # Issuer for the other tenant, but ``tid`` claims ours: never accepted.
    claims = {**id_claims(_OTHER_TENANT, nonce=_NONCE), "tid": TENANT}
    with pytest.raises(IdTokenError):
        await _identity(FakeMicrosoft("common"), sign(claims))


@pytest.mark.parametrize(
    "tenant, claims, trusted",
    [
        (TENANT, {}, True),
        (TENANT, {"acct": 1}, False),
        (TENANT, {"acct": "1"}, False),
        (TENANT, {"idp": "https://sts.windows.net/other/"}, False),
        (TENANT, {"idp": f"https://sts.windows.net/{TENANT}/"}, True),
        (TENANT, {"idp": f"https://login.microsoftonline.com/{TENANT}/v2.0"}, True),
        (TENANT, {"preferred_username": "jane_x.com#EXT#@corp.onmicrosoft.com"}, False),
        (TENANT, {"preferred_username": None}, False),
        (TENANT, {"idp": ["https://sts.windows.net/other/"]}, False),
        ("common", {}, False),
    ],
    ids=[
        "member",
        "guest-acct-int",
        "guest-acct-string",
        "guest-idp",
        "home-idp-v1",
        "home-idp-v2",
        "guest-ext",
        "no-username",
        "idp-list",
        "common",
    ],
)
async def test_trust_needs_a_member_of_the_pinned_tenant(tenant, claims, trusted):
    token = sign(id_claims(nonce=_NONCE, **claims))
    assert (await _identity(FakeMicrosoft(tenant), token, trust=True)).email_verified is trusted


@pytest.mark.parametrize(
    "oid, graph_id",
    [
        (OID, OID),
        ("00000000-0000-0000-1a2b-3c4d5e6f7a8b", "1a2b3c4d5e6f7a8b"),
    ],
    ids=["work-or-school", "personal"],
)
def test_account_ids_match_what_graph_returned(oid, graph_id):
    assert graph_account_id(oid) == graph_id


async def test_a_non_email_username_is_no_email():
    token = sign(id_claims(nonce=_NONCE, preferred_username="+43 1 234 5678"))
    assert (await _identity(FakeMicrosoft(), token)).email is None


async def test_the_upn_claim_wins_over_an_alternate_login_alias():
    claims = id_claims(nonce=_NONCE, preferred_username="alias@corp.com", upn="jane@corp.com")
    assert (await _identity(FakeMicrosoft(), sign(claims))).email == "jane@corp.com"


_DOMAINS = frozenset({"corp.com"})


@pytest.mark.parametrize(
    "tenant, claims, email, verified",
    [
        (TENANT, {}, "jane@corp.com", True),
        (
            TENANT,
            {"upn": "Jane@corp.com", "email": "other@corp.com", "xms_edov": True},
            "Jane@corp.com",
            True,
        ),
        # ``email`` is user-editable: only a domain Entra verified (xms_edov) counts.
        (TENANT, {"preferred_username": "j@x.org", "email": "jane@corp.com"}, "j@x.org", False),
        (
            TENANT,
            {"preferred_username": "j@x.org", "email": "jane@corp.com", "xms_edov": True},
            "jane@corp.com",
            True,
        ),
        (TENANT, {"preferred_username": "jane@mail.corp.com"}, "jane@mail.corp.com", False),
        (TENANT, {"idp": "https://sts.windows.net/other/"}, "jane@corp.com", False),
        ("common", {}, "jane@corp.com", False),
        # A guest UPN must not be rescued by an alternate username on a listed domain.
        (
            TENANT,
            {
                "upn": "jane_corp.com#EXT#@tenant.onmicrosoft.com",
                "preferred_username": "jane@corp.com",
            },
            "jane_corp.com#EXT#@tenant.onmicrosoft.com",
            False,
        ),
    ],
    ids=[
        "upn-on-domain",
        "upn-order-and-case-preserved",
        "email-unverified",
        "email-xms-edov",
        "subdomain",
        "guest",
        "common",
        "guest-upn-alias",
    ],
)
async def test_trusted_domains_need_a_member(tenant, claims, email, verified):
    token = sign(id_claims(nonce=_NONCE, **claims))
    identity = await FakeMicrosoft(tenant).identity(
        {"id_token": token}, _NONCE, trust_email=False, trusted_domains=_DOMAINS
    )
    assert (identity.email, identity.email_verified) == (email, verified)


async def test_the_username_stays_the_sign_in_name_when_a_domain_email_wins():
    claims = id_claims(
        nonce=_NONCE,
        preferred_username="jane@tenant.onmicrosoft.com",
        email="jane@corp.com",
        xms_edov=True,
    )
    identity = await FakeMicrosoft().identity(
        {"id_token": sign(claims)}, _NONCE, trust_email=False, trusted_domains=_DOMAINS
    )
    assert (identity.email, identity.username) == ("jane@corp.com", "jane@tenant.onmicrosoft.com")


@pytest.mark.parametrize(
    "source",
    [
        "id_token",
        "userinfo",
        "other_verified_userinfo",
        "other_unverified_userinfo",
        "same_email_userinfo",
        "unmarked_userinfo",
        "casefold_userinfo",
    ],
)
@pytest.mark.parametrize(
    "verification,allows_trust",
    [
        ({}, True),
        ({"email_verified": None}, False),
        ({"email_verified": 0}, False),
        ({"email_verified": "false"}, False),
    ],
)
@pytest.mark.parametrize(
    "email,upn,verified",
    [
        ("STRASSE@corp.com", "strasse@corp.com", True),
        ("straße@corp.com", "strasse@corp.com", False),
        ("ﬀ@corp.com", "ff@corp.com", False),
        (" staff@corp.com", "staff@corp.com", False),
        ("é@corp.com", "e\u0301@corp.com", False),
        ("victim@corp.com", "other@corp.com", False),
    ],
)
async def test_generic_entra_proof_uses_the_linked_email_comparison(
    httpx_mock, source, verification, allows_trust, email, upn, verified
):
    issuer = f"https://login.microsoftonline.com/{TENANT}/v2.0"
    discovery = f"{issuer}/.well-known/openid-configuration"
    httpx_mock.add_response(
        url=discovery,
        json={
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "jwks_uri": f"{issuer}/keys",
            "userinfo_endpoint": f"{issuer}/userinfo",
        },
    )
    client = GenericOidc(
        CLIENT_ID, "secret", discovery, allowed_issuers=[issuer], trust_email_from_issuer=True
    )
    client._jwks = FakeMicrosoft()._cache(TENANT)
    claims = id_claims(nonce=_NONCE, upn=upn, preferred_username=upn)
    if source not in {"userinfo", "same_email_userinfo"}:
        claims.update(verification)
    fallback = source in {"userinfo", "unmarked_userinfo"}
    token = {"id_token": sign({**claims, "email": None if fallback else email})}
    if source != "id_token":
        token["access_token"] = "access"
        same_email = fallback or source == "same_email_userinfo"
        profile = {"sub": "pairwise-sub", "email": email if same_email else "unrelated@corp.com"}
        if source == "casefold_userinfo":
            profile["email"] = upn
        if source != "unmarked_userinfo":
            profile.update(
                verification
                if same_email
                else {"email_verified": source in {"other_verified_userinfo", "casefold_userinfo"}}
            )
        httpx_mock.add_response(url=f"{issuer}/userinfo", json=profile)
    identity = await client.identity(token, _NONCE)
    assert identity.email == email
    assert identity.email_verified is (verified and allows_trust)
