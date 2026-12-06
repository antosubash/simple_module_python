"""Tests for UsersSettings."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize("role", ["admin", " Admin "])
def test_local_signup_cannot_grant_admin(role):
    from pydantic import ValidationError
    from users.core.settings import UsersSettings

    with pytest.raises(ValidationError) as exc:
        UsersSettings(signup_default_role=role)
    assert exc.value.errors()[0]["loc"] == ("signup_default_role",)


class TestUsersSettingsDefaults:
    def test_entra_member_claim_default_false(self):
        from users.core.settings import UsersSettings

        assert UsersSettings().oauth_oidc_entra_require_member_claim is False

    def test_allow_signup_default_false(self):
        from users.core.settings import UsersSettings

        s = UsersSettings()
        assert s.allow_signup is False

    def test_require_verification_default_true(self):
        from users.core.settings import UsersSettings

        s = UsersSettings()
        assert s.require_verification is True

    def test_cookie_name_default(self):
        from users.core.settings import UsersSettings

        s = UsersSettings()
        assert s.cookie_name == "sm_auth"

    def test_cookie_samesite_default(self):
        from users.core.settings import UsersSettings

        s = UsersSettings()
        assert s.cookie_samesite == "lax"

    def test_cookie_samesite_is_case_insensitive(self):
        from users.core.settings import UsersSettings

        assert UsersSettings(cookie_samesite="Strict").cookie_samesite == "strict"

    def test_cookie_samesite_rejects_unknown_values(self):
        from pydantic import ValidationError
        from users.core.settings import UsersSettings

        with pytest.raises(ValidationError):
            UsersSettings(cookie_samesite="sideways")

    def test_account_links_default_to_inheriting_host(self):
        from users.core.settings import UsersSettings

        s = UsersSettings()
        assert s.base_url == ""


class TestUsersSettingsDbOverrides:
    """After the env→DB migration these values come through ``hydrate_settings``."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("field", ["allow_signup", "oauth_oidc_entra_require_member_claim"])
    async def test_boolean_override_from_db(self, db_session, field):
        from settings.core.service import SettingService
        from settings.module_settings.store import SettingsStore
        from simple_module_core.settings.settings_hydrate import hydrate_settings
        from users.core.settings import UsersSettings

        store = SettingsStore(SettingService(db_session))
        if field == "oauth_oidc_entra_require_member_claim":
            # Strict mode needs a pinned Entra tenant issuer (#1402).
            issuer = "https://login.microsoftonline.com/6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b/v2.0"
            await store.set_override("users", "oauth_oidc_allowed_issuers", f'["{issuer}"]', "json")
        await store.set_override("users", field, "true", "bool")

        cfg = await hydrate_settings(UsersSettings, store, "users")
        assert getattr(cfg, field) is True

    @pytest.mark.asyncio
    async def test_base_url_override_from_db(self, db_session):
        from settings.core.service import SettingService
        from settings.module_settings.store import SettingsStore
        from simple_module_core.settings.settings_hydrate import hydrate_settings
        from users.core.settings import UsersSettings

        store = SettingsStore(SettingService(db_session))
        await store.set_override("users", "base_url", "https://example.com", "string")

        cfg = await hydrate_settings(UsersSettings, store, "users")
        assert cfg.base_url == "https://example.com"

    def test_env_vars_are_ignored(self, monkeypatch):
        """Setting SM_USERS_* must not affect UsersSettings() after the migration."""
        monkeypatch.setenv("SM_USERS_ALLOW_SIGNUP", "true")
        from users.core.settings import UsersSettings

        s = UsersSettings()
        assert s.allow_signup is False


def test_production_needs_no_separate_token_secrets(monkeypatch):
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    from users.core.settings import UsersSettings

    assert UsersSettings().require_verification is True
