"""Validation of what operators may configure."""

import pytest
from next_identity.core.settings import NextIdentitySettings
from pydantic import ValidationError

COMPLETE = {
    "issuer": "https://auth.example.com",
    "client_id": "app",
    "app_url": "https://app.example.com",
}


def test_admin_emails_are_normalised():
    settings = NextIdentitySettings(admin_emails=[" Ada@Example.com ", "", "ada@example.com"])
    assert settings.admin_emails == ["ada@example.com"]


@pytest.mark.parametrize("address", ["ceo@boßgroup.com", "ceo@\u212aelvin.com"])
def test_non_ascii_admin_emails_are_refused(address):
    with pytest.raises(ValidationError, match="ASCII"):
        NextIdentitySettings(admin_emails=[address])


def test_no_admins_by_default():
    assert NextIdentitySettings().admin_emails == []


def test_admin_cannot_be_a_default_role():
    with pytest.raises(ValidationError, match="admin can't be one"):
        NextIdentitySettings(default_roles=["user", "admin"])


def test_production_accepts_a_public_client(monkeypatch):
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    assert NextIdentitySettings(**COMPLETE).client_secret == ""


@pytest.mark.parametrize("missing", sorted(COMPLETE))
def test_production_needs_the_connection(monkeypatch, missing):
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    with pytest.raises(ValidationError, match=missing):
        NextIdentitySettings(**{**COMPLETE, missing: ""})


def test_production_refuses_plain_http(monkeypatch):
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    with pytest.raises(ValidationError, match="Plain http"):
        NextIdentitySettings(**COMPLETE, allow_http=True)
