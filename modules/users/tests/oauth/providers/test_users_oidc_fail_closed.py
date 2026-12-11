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

        def _signed(sub: str, email: str, acct: int) -> dict[str, str]:
            return {
                "id_token": idp.sign(
                    {
                        "iss": _ENTRA,
                        "aud": "client",
                        "sub": sub,
                        "nonce": "nonce",
                        "tid": _TENANT,
                        "email": email,
                        "email_verified": True,
                        "acct": acct,
                    }
                )
            }

        with pytest.raises(IdTokenError, match="guest"):
            await provider.get_identity(_signed("guest", "guest@example.com", 1), _LOGIN)
        identity = await provider.get_identity(_signed("member", "staff@example.com", 0), _LOGIN)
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
@pytest.mark.parametrize("pause_at", ["exchange", "profile"])
async def test_inflight_oidc_callback_refuses_after_reload_disables_oidc(
    monkeypatch, tmp_path, pause_at
):
    import users.oauth.api as oauth_api

    app, ctx = await _build_users_app(
        monkeypatch,
        allow_signup=True,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'oidc_race.db'}",
    )
    try:
        entered_pause = asyncio.Event()
        resume_pause = asyncio.Event()

        class _SlowOidcClient:
            async def get_authorization_url(self, redirect_uri: str, state: str, **_kw) -> str:
                return f"https://idp.example/authorize?state={state}"

            async def get_access_token(self, code: str, redirect_uri: str, **_kw) -> dict:
                if pause_at == "exchange":
                    entered_pause.set()
                    await resume_pause.wait()
                return {"access_token": "tok"}

            async def get_profile(self, token: str) -> dict:
                return {"sub": "sub-1", "email": "alice@example.com", "email_verified": True}

            async def get_id_email(self, token: str) -> tuple[str, str]:
                return "sub-1", "alice@example.com"

        if pause_at == "profile":
            real_record_profile = oauth_api.record_profile

            async def _paused_record_profile(*args, **kwargs):
                await real_record_profile(*args, **kwargs)
                entered_pause.set()
                await resume_pause.wait()

            monkeypatch.setattr(oauth_api, "record_profile", _paused_record_profile)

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
            try:
                await asyncio.wait_for(entered_pause.wait(), timeout=5.0)
                broken = _broken_oidc_overrides(f"{_ENTRA}/.well-known/openid-configuration")
                if pause_at == "exchange":
                    async with app.state.sm.db.session_factory() as db:
                        store = SettingsStore(SettingService(db))
                        for key, (val, vtype) in broken.items():
                            await store.set_override("users", key, val, vtype)
                        await finalize_session(db)
                        await reload_package(app, app.state.sm.event_bus, store, "users")
                else:
                    # cb_task holds SQLite's single write lock during record_profile, so
                    # apply the failed-closed hydrated snapshot directly as reload would.
                    app.state.users.settings = build_settings(UsersSettings, broken, lenient=True)
                    app.state.users.oauth_clients.pop("oidc", None)

                assert app.state.users.settings.oidc_failed_closed is True
                resume_pause.set()
                response = await asyncio.wait_for(cb_task, timeout=5.0)
            finally:
                resume_pause.set()
                if not cb_task.done():
                    cb_task.cancel()
                    await asyncio.gather(cb_task, return_exceptions=True)

        assert response.status_code == 503
        assert response.json()["detail"] == "OAUTH_PROVIDER_UNAVAILABLE"
        assert not any(
            cookie.startswith("sm_auth=") for cookie in response.headers.get_list("set-cookie")
        )
        if pause_at == "exchange":
            assert await user_row(app, "alice@example.com") is None
    finally:
        await ctx.__aexit__(None, None, None)
