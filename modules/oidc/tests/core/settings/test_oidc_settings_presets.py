"""Tests for preset-driven OidcSettings resolution."""

from __future__ import annotations

import pytest
from oidc.core.settings import OidcSettings
from pydantic import ValidationError


def test_entra_preset_derives_discovery_url_and_claims():
    s = OidcSettings(
        provider="entra",
        tenant_id="11111111-2222-3333-4444-555555555555",
        client_id="my-app",
        client_secret="secret",
    )
    assert s.discovery_url == (
        "https://login.microsoftonline.com/"
        "11111111-2222-3333-4444-555555555555/v2.0/.well-known/openid-configuration"
    )
    assert s.uid_claim == "oid"
    assert s.roles_claim_path == "roles"
    assert s.scope == "openid email profile offline_access"


def test_explicit_discovery_url_wins_over_tenant():
    s = OidcSettings(
        provider="entra",
        tenant_id="tid",
        discovery_url="https://custom/.well-known/openid-configuration",
        client_id="my-app",
        client_secret="secret",
    )
    assert s.discovery_url == "https://custom/.well-known/openid-configuration"


def test_generic_preset_defaults_to_sub():
    s = OidcSettings(
        provider="generic",
        discovery_url="https://issuer/.well-known/openid-configuration",
        client_id="my-app",
        client_secret="secret",
    )
    assert s.uid_claim == "sub"
    assert s.roles_claim_path == ""


def test_explicit_claim_overrides_preset():
    s = OidcSettings(
        provider="entra",
        tenant_id="tid",
        client_id="my-app",
        client_secret="secret",
        uid_claim="sub",
        roles_claim_path="resource_access.my-app.roles",
    )
    assert s.uid_claim == "sub"
    assert s.roles_claim_path == "resource_access.my-app.roles"


def test_unknown_provider_rejected():
    with pytest.raises(ValidationError, match="Unknown OIDC preset"):
        OidcSettings(provider="does-not-exist")


@pytest.mark.parametrize("tenant", ["common", "organizations", "consumers", "COMMON"])
def test_entra_single_tenant_only(tenant):
    with pytest.raises(ValidationError, match="single-tenant"):
        OidcSettings(provider="entra", tenant_id=tenant)


def test_bare_environment_cannot_override_db_policy(monkeypatch):
    monkeypatch.setenv("UID_CLAIM", "attacker")
    monkeypatch.setenv("SM_OIDC_UID_CLAIM", "attacker")
    assert OidcSettings().uid_claim == "sub"


def test_redirect_and_bearer_defaults():
    settings = OidcSettings(client_id="app")
    assert settings.api_audience == ""
    assert settings.trust_tenant_claim is False


def test_production_missing_fields_have_field_location(monkeypatch):
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    with pytest.raises(ValidationError) as exc:
        OidcSettings(discovery_url="", client_id="", client_secret="")
    assert exc.value.errors()[0]["loc"] == ("discovery_url",)


def test_restart_fields_marked():
    fields = OidcSettings.model_fields
    for name in (
        "provider",
        "discovery_url",
        "tenant_id",
        "client_id",
        "client_secret",
        "jwks_cache_ttl_seconds",
    ):
        extra = fields[name].json_schema_extra
        assert isinstance(extra, dict)
        assert extra["requires_restart"] is True


def test_roles_claim_path_is_seeded_from_env_for_the_first_admin():
    # Read at import time like the other bootstrap fields, so check it in a
    # fresh interpreter rather than reloading the module under test.
    import os
    import subprocess
    import sys

    code = "from oidc.core.settings import OidcSettings; print(OidcSettings().roles_claim_path)"
    env = {**os.environ, "SM_OIDC_ROLES_CLAIM_PATH": "realm_access.roles"}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "realm_access.roles"


def test_warn_ignored_env_vars_skips_active_oidc_env_vars():
    from simple_module_core.settings.settings_base import warn_ignored_env_vars

    warned = warn_ignored_env_vars(
        OidcSettings,
        package="oidc",
        environ={
            "SM_OIDC_CLIENT_SECRET": "live-secret",
            "SM_OIDC_ROLES_CLAIM_PATH": "roles",
            "SM_OIDC_OBSOLETE_FLAG": "1",
        },
    )
    assert warned == ["SM_OIDC_OBSOLETE_FLAG"]
