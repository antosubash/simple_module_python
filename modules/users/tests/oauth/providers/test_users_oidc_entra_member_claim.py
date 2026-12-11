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


def test_invalid_stored_strict_mode_fails_closed_for_oidc(caplog):
    from simple_module_core.settings.stored_settings import construct_leniently
    from users.oauth import build_clients

    settings = construct_leniently(
        UsersSettings,
        {
            "allow_signup": True,
            "oauth_google_client_id": "g-id",
            "oauth_google_client_secret": "g-secret",
            "oauth_oidc_client_id": "client",
            "oauth_oidc_client_secret": "secret",
            "oauth_oidc_discovery_url": f"{_ENTRA}/.well-known/openid-configuration",
            "oauth_oidc_entra_require_member_claim": True,
            "oauth_oidc_allowed_issuers": [],
        },
    )
    assert settings.allow_signup is True
    assert settings.oauth_oidc_entra_require_member_claim is False
    assert settings.oidc_failed_closed is True
    assert build_builtin("oidc", settings) is None
    assert [p.name for p in build_clients(settings)] == ["google"]
    assert "oauth_oidc_entra_require_member_claim" in caplog.text
    assert "users.oauth.oidc_disabled_invalid_policy" in caplog.text


@pytest.mark.parametrize(
    "bad_override",
    [
        {"oauth_oidc_allowed_issuers": ('["not-a-url"]', "json")},
        {"oauth_oidc_allowed_issuers": ("not-valid-json", "json")},
        {"oauth_oidc_associate_by_email": ("not-a-bool", "bool")},
        {"oauth_oidc_entra_require_member_claim": ("not-a-bool", "bool")},
    ],
)
def test_invalid_stored_oidc_restrictions_fail_closed(bad_override):
    from simple_module_core.settings.settings_hydrate import build_settings

    settings = build_settings(
        UsersSettings,
        {
            "oauth_oidc_client_id": ("client", "string"),
            "oauth_oidc_client_secret": ("secret", "string"),
            "oauth_oidc_discovery_url": (f"{_ENTRA}/.well-known/openid-configuration", "string"),
            **bad_override,
        },
        lenient=True,
    )
    assert settings.oidc_failed_closed is True
    assert build_builtin("oidc", settings) is None


def test_invalid_stored_email_trust_drops_trust_without_disabling_oidc():
    from simple_module_core.settings.stored_settings import construct_leniently

    settings = construct_leniently(
        UsersSettings,
        {
            "oauth_oidc_allowed_issuers": [],
            "oauth_oidc_trust_email_from_issuer": True,
        },
    )
    assert settings.oauth_oidc_trust_email_from_issuer is False
    assert settings.oidc_failed_closed is False


@pytest.mark.asyncio
async def test_admin_can_fix_failed_closed_oidc_settings_via_reload(db_session, httpx_mock):
    from dataclasses import dataclass

    from fastapi import FastAPI
    from settings.contracts.events import SettingsReloaded
    from settings.core.service import SettingService
    from settings.core.services import SettingsServices
    from settings.core.settings import SettingsSettings
    from settings.module_settings.reload import apply_changes_and_reload
    from settings.module_settings.store import SettingsStore
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.settings.module_settings import register_module_settings
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_db.engine.transaction import finalize_session

    @dataclass
    class _Services:
        settings: UsersSettings

    idp = OidcTestIssuer(_ENTRA)
    httpx_mock.add_response(url=idp.discovery_url, json=idp.discovery())
    httpx_mock.add_response(url=idp.jwks_url, json=idp.jwks())

    store = SettingsStore(SettingService(db_session))
    for key, val, vtype in [
        ("oauth_oidc_client_id", "client", "string"),
        ("oauth_oidc_client_secret", "secret", "string"),
        ("oauth_oidc_discovery_url", idp.discovery_url, "string"),
        ("oauth_oidc_allowed_issuers", "[]", "json"),
        ("oauth_oidc_entra_require_member_claim", "true", "bool"),
    ]:
        await store.set_override("users", key, val, vtype)
    await finalize_session(db_session)

    bus = EventBus()
    events: list[SettingsReloaded] = []

    async def on_reload(evt: SettingsReloaded) -> None:
        events.append(evt)

    bus.subscribe(SettingsReloaded, on_reload)

    app = FastAPI()
    app.state.settings = SettingsServices(settings=SettingsSettings())
    register_module_settings(app, "users", UsersSettings, lambda s: _Services(settings=s))
    app.state.users.settings = await hydrate_settings(UsersSettings, store, "users", lenient=True)

    # Boot hydrated leniently and failed closed for OIDC.
    assert app.state.users.settings.oidc_failed_closed is True
    assert build_builtin("oidc", app.state.users.settings) is None

    # Saving an unrelated setting keeps OIDC failed closed.
    await apply_changes_and_reload(app, bus, store, package="users", changes={"allow_signup": True})
    await finalize_session(db_session)
    assert app.state.users.settings.allow_signup is True
    assert app.state.users.settings.oidc_failed_closed is True
    assert build_builtin("oidc", app.state.users.settings) is None

    # Fixing the issuer allowlist re-enables OIDC with strict member enforcement intact.
    await apply_changes_and_reload(
        app, bus, store, package="users", changes={"oauth_oidc_allowed_issuers": [_ENTRA]}
    )
    await finalize_session(db_session)
    assert app.state.users.settings.oidc_failed_closed is False
    assert app.state.users.settings.oauth_oidc_entra_require_member_claim is True
    assert any("oauth_oidc_allowed_issuers" in evt.changed for evt in events)

    provider = build_builtin("oidc", app.state.users.settings)
    assert provider is not None
    guest_token = {
        "id_token": idp.sign(
            {
                "iss": _ENTRA,
                "aud": "client",
                "sub": "guest",
                "nonce": "nonce",
                "tid": _TENANT,
                "email": "guest@example.com",
                "email_verified": True,
                "acct": 1,
            }
        )
    }
    with pytest.raises(IdTokenError, match="guest"):
        await provider.get_identity(guest_token, _LOGIN)

    member_token = {
        "id_token": idp.sign(
            {
                "iss": _ENTRA,
                "aud": "client",
                "sub": "member",
                "nonce": "nonce",
                "tid": _TENANT,
                "email": "staff@example.com",
                "email_verified": True,
                "acct": 0,
            }
        )
    }
    identity = await provider.get_identity(member_token, _LOGIN)
    assert identity.email == "staff@example.com"


@pytest.mark.asyncio
async def test_admin_clearing_invalid_strict_mode_reloads_and_reenables_oidc(db_session):
    from dataclasses import dataclass

    from fastapi import FastAPI
    from settings.contracts.events import SettingsReloaded
    from settings.core.service import SettingService
    from settings.core.services import SettingsServices
    from settings.core.settings import SettingsSettings
    from settings.module_settings.reload import apply_changes_and_reload
    from settings.module_settings.store import SettingsStore
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.settings.module_settings import register_module_settings
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_db.engine.transaction import finalize_session

    @dataclass
    class _Services:
        settings: UsersSettings

    store = SettingsStore(SettingService(db_session))
    for key, val, vtype in [
        ("oauth_oidc_client_id", "client", "string"),
        ("oauth_oidc_client_secret", "secret", "string"),
        ("oauth_oidc_discovery_url", f"{_ENTRA}/.well-known/openid-configuration", "string"),
        ("oauth_oidc_allowed_issuers", "[]", "json"),
        ("oauth_oidc_entra_require_member_claim", "true", "bool"),
    ]:
        await store.set_override("users", key, val, vtype)
    await finalize_session(db_session)

    bus = EventBus()
    events: list[SettingsReloaded] = []

    async def on_reload(evt: SettingsReloaded) -> None:
        events.append(evt)

    bus.subscribe(SettingsReloaded, on_reload)

    app = FastAPI()
    app.state.settings = SettingsServices(settings=SettingsSettings())
    register_module_settings(app, "users", UsersSettings, lambda s: _Services(settings=s))
    app.state.users.settings = await hydrate_settings(UsersSettings, store, "users", lenient=True)
    assert app.state.users.settings.oidc_failed_closed is True

    # Explicitly saving False clears the broken override and fires SettingsReloaded.
    await apply_changes_and_reload(
        app,
        bus,
        store,
        package="users",
        changes={"oauth_oidc_entra_require_member_claim": False},
    )
    await finalize_session(db_session)
    assert app.state.users.settings.oidc_failed_closed is False
    assert events == [
        SettingsReloaded(package="users", changed=("oauth_oidc_entra_require_member_claim",))
    ]
