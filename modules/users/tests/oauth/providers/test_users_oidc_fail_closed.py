"""Fail-closed lenient hydration and reload recovery for generic OIDC (#1404)."""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from _users_app_builders import _build_users_app, user_row
from settings.core.invalidation import reload_package
from settings.core.service import SettingService
from settings.module_settings.reload import apply_changes_and_reload, clear_override_and_reload
from settings.module_settings.store import SettingsStore
from simple_module_core.settings.settings_hydrate import build_settings
from simple_module_core.settings.stored_settings import construct_leniently
from simple_module_db.engine.transaction import finalize_session
from simple_module_test import OidcTestIssuer
from users.core.settings import UsersSettings
from users.oauth import build_clients
from users.oauth.builtins import build_builtin
from users.oauth.microsoft import IdTokenError
from users.oauth.providers import LoginSecrets, OAuthProvider

_TENANT = "11111111-1111-1111-1111-111111111111"
_ENTRA = f"https://login.microsoftonline.com/{_TENANT}/v2.0"
_LOGIN: LoginSecrets = {"verifier": "v", "nonce": "nonce"}


def _broken_oidc_overrides(discovery_url: str) -> dict[str, tuple[str, str]]:
    return {
        "oauth_oidc_client_id": ("client", "string"),
        "oauth_oidc_client_secret": ("secret", "string"),
        "oauth_oidc_discovery_url": (discovery_url, "string"),
        "oauth_oidc_allowed_issuers": ("[]", "json"),
        "oauth_oidc_entra_require_member_claim": ("true", "bool"),
    }


def test_invalid_stored_strict_mode_fails_closed_for_oidc(caplog):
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
async def test_snapshot_save_keeps_failed_closed_oidc_until_fixed(monkeypatch, httpx_mock):
    idp = OidcTestIssuer(_ENTRA)
    httpx_mock.add_response(url=idp.discovery_url, json=idp.discovery())
    httpx_mock.add_response(url=idp.jwks_url, json=idp.jwks())

    app, ctx = await _build_users_app(
        monkeypatch,
        allow_signup=False,
        overrides=_broken_oidc_overrides(idp.discovery_url),
    )
    try:
        assert app.state.users.settings.oidc_failed_closed is True
        assert "oidc" not in app.state.users.oauth_clients

        # Saving an unrelated setting through a full settings snapshot (echoing
        # hydrated fallback defaults) must NOT delete the invalid row or re-enable OIDC.
        snapshot = app.state.users.settings.model_dump()
        snapshot["allow_signup"] = True
        async with app.state.sm.db.session_factory() as db:
            store = SettingsStore(SettingService(db))
            await apply_changes_and_reload(
                app, app.state.sm.event_bus, store, package="users", changes=snapshot
            )
            await finalize_session(db)
            overrides = await store.get_overrides("users")
        assert overrides["oauth_oidc_entra_require_member_claim"] == ("true", "bool")
        assert app.state.users.settings.allow_signup is True
        assert app.state.users.settings.oidc_failed_closed is True
        assert "oidc" not in app.state.users.oauth_clients

        # Fixing the issuer allowlist rebuilds the cached OIDC provider with strict enforcement.
        async with app.state.sm.db.session_factory() as db:
            store = SettingsStore(SettingService(db))
            await apply_changes_and_reload(
                app,
                app.state.sm.event_bus,
                store,
                package="users",
                changes={"oauth_oidc_allowed_issuers": [_ENTRA]},
            )
            await finalize_session(db)
        assert app.state.users.settings.oidc_failed_closed is False
        assert app.state.users.settings.oauth_oidc_entra_require_member_claim is True
        provider = app.state.users.oauth_clients["oidc"]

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
    finally:
        await ctx.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_explicit_reset_clears_failed_closed_oidc_and_rebuilds_cache(monkeypatch):
    app, ctx = await _build_users_app(
        monkeypatch,
        allow_signup=False,
        overrides=_broken_oidc_overrides(f"{_ENTRA}/.well-known/openid-configuration"),
    )
    try:
        assert app.state.users.settings.oidc_failed_closed is True
        assert "oidc" not in app.state.users.oauth_clients

        async with app.state.sm.db.session_factory() as db:
            store = SettingsStore(SettingService(db))
            await clear_override_and_reload(
                app,
                app.state.sm.event_bus,
                store,
                package="users",
                field="oauth_oidc_entra_require_member_claim",
            )
            await finalize_session(db)

        assert app.state.users.settings.oidc_failed_closed is False
        assert "oidc" in app.state.users.oauth_clients
    finally:
        await ctx.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_inflight_oidc_callback_refuses_after_reload_disables_oidc(monkeypatch):
    app, ctx = await _build_users_app(monkeypatch, allow_signup=True)
    try:
        entered_exchange = asyncio.Event()
        resume_exchange = asyncio.Event()

        class _SlowOidcClient:
            async def get_authorization_url(self, redirect_uri: str, state: str, **_kw) -> str:
                return f"https://idp.example/authorize?state={state}"

            async def get_access_token(self, code: str, redirect_uri: str, **_kw) -> dict:
                entered_exchange.set()
                await resume_exchange.wait()
                return {"access_token": "tok"}

            async def get_profile(self, token: str) -> dict:
                return {"sub": "sub-1", "email": "alice@example.com", "email_verified": True}

            async def get_id_email(self, token: str) -> tuple[str, str]:
                return "sub-1", "alice@example.com"

        app.state.users.oauth_clients["oidc"] = OAuthProvider(
            name="oidc",
            display_name="OIDC",
            client=_SlowOidcClient(),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            begin = await client.get("/api/users/auth/oidc/login", follow_redirects=False)
            assert begin.status_code == 302
            state = parse_qs(urlparse(begin.headers["location"]).query)["state"][0]

            cb_task = asyncio.create_task(
                client.get(
                    "/api/users/auth/oidc/callback",
                    params={"code": "ok", "state": state},
                    follow_redirects=False,
                )
            )
            await entered_exchange.wait()

            # While code exchange is in flight, reload settings with a broken OIDC restriction.
            async with app.state.sm.db.session_factory() as db:
                store = SettingsStore(SettingService(db))
                for key, (val, vtype) in _broken_oidc_overrides(
                    f"{_ENTRA}/.well-known/openid-configuration"
                ).items():
                    await store.set_override("users", key, val, vtype)
                await finalize_session(db)
                await reload_package(app, app.state.sm.event_bus, store, "users")

            assert app.state.users.settings.oidc_failed_closed is True
            resume_exchange.set()
            response = await cb_task

        assert response.status_code == 503
        assert response.json()["detail"] == "OAUTH_PROVIDER_UNAVAILABLE"
        assert not any(
            cookie.startswith("sm_auth=") for cookie in response.headers.get_list("set-cookie")
        )
        assert await user_row(app, "alice@example.com") is None
    finally:
        await ctx.__aexit__(None, None, None)
