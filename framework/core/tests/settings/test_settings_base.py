"""DB-backed settings isolation and shared link-base validation.

``DbBackedSettings`` must not read the environment at all — GH #283.

The bug this guards was reported against ``background_tasks``, but the cause
was shared by every bundled settings class: subclassing ``BaseSettings``
without an ``env_prefix`` doesn't disable env reads, it un-namespaces them.
Fields then resolve from bare names — ``password``, ``backend``, ``base_url``
— which are common enough in a container that an unrelated component setting
one silently reconfigures the app.
"""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from simple_module_core.settings.module_settings import register_module_settings
from simple_module_core.settings.settings_base import DbBackedSettings, warn_ignored_env_vars
from simple_module_core.settings.url_validation import validate_http_base_url


class _Example(DbBackedSettings):
    password: str = ""
    backend: str = "filesystem"
    base_url: str = "http://localhost:8000"
    enabled: bool = False
    retries: int = 3


class _LeakyExample(BaseSettings):
    """The old shape, kept as the contrast the test is asserting against."""

    password: str = ""


def test_bare_field_names_are_not_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("password", "hunter2")
    monkeypatch.setenv("backend", "s3")
    monkeypatch.setenv("base_url", "http://evil.example.com")
    monkeypatch.setenv("enabled", "true")
    monkeypatch.setenv("retries", "99")

    settings = _Example()

    assert settings.password == ""
    assert settings.backend == "filesystem"
    assert settings.base_url == "http://localhost:8000"
    assert settings.enabled is False
    assert settings.retries == 3


def test_plain_base_settings_would_have_read_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the behaviour being defended against, so the test can't quietly pass."""
    monkeypatch.setenv("password", "hunter2")

    assert _LeakyExample().password == "hunter2"


def test_uppercase_names_are_ignored_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """pydantic-settings matches env case-insensitively by default."""
    monkeypatch.setenv("PASSWORD", "hunter2")

    assert _Example().password == ""


def test_constructor_values_still_win() -> None:
    """Hydration from the DB goes through the constructor, so it must work."""
    settings = _Example(password="from-db", retries=7)

    assert settings.password == "from-db"
    assert settings.retries == 7


def test_dotenv_file_is_not_read(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """The host loads `.env` into `os.environ`; these classes still ignore it."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("password=from-dotenv\n", encoding="utf-8")

    assert _Example().password == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (" \t\n ", ""),
        ("  https://EXAMPLE.com/app/  ", "https://EXAMPLE.com/app/"),
        ("https://example.com/" + "a" * 2063, "https://example.com/" + "a" * 2063),
    ],
)
def test_core_http_base_url_preserves_trimmed_input(value: str, expected: str) -> None:
    assert validate_http_base_url(value, "link_base") == expected


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "https:///example.com",
        "https://:password@example.com",
        "https://@example.com",
        "https://example.com/path\x7f",
        "https://example.com/path\tsegment",
        "https://example.com\\path",
        "https://example.com/app?",
        "https://example.com/app#section",
        "https://example.com/" + "a" * 2064,
    ],
)
def test_core_http_base_url_errors_identify_callers_field(value: str) -> None:
    with pytest.raises(ValueError, match="link_base must be an absolute http\\(s\\) URL"):
        validate_http_base_url(value, "link_base")


class _PrefixedDbSettings(DbBackedSettings):
    model_config = SettingsConfigDict(env_prefix="SM_AI_", extra="ignore")

    api_key: str = ""
    model_name: str = Field(default="gpt-5", alias="model")


class _EnvBackedSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SM_WORKER_", extra="ignore")

    broker_url: str = "redis://localhost:6379/0"


def test_warn_ignored_env_vars_matches_package_prefix_and_redacts_values(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret_val = "super-secret-value-never-log-me"
    monkeypatch.setenv("SM_MAIL_PASSWORD", secret_val)
    monkeypatch.setenv("sm_mail_retries", "12")
    monkeypatch.setenv("SM_MAIL_LEGACY_FLAG", "yes")
    monkeypatch.setenv("SM_OTHER_PASSWORD", "unrelated")
    monkeypatch.setenv("PASSWORD", "bare-unrelated")

    with caplog.at_level(logging.WARNING, logger="simple_module_core.settings.settings_base"):
        warned = warn_ignored_env_vars(_Example, package="mail")

    assert warned == ["SM_MAIL_LEGACY_FLAG", "SM_MAIL_PASSWORD", "sm_mail_retries"]
    assert len(caplog.records) == 3
    messages = [r.getMessage() for r in caplog.records]
    assert any("SM_MAIL_PASSWORD" in m and "mail.password" in m for m in messages)
    assert any("sm_mail_retries" in m and "mail.retries" in m for m in messages)
    assert any("SM_MAIL_LEGACY_FLAG" in m and "mail (_Example)" in m for m in messages)
    assert all(secret_val not in m for m in messages)


def test_warn_ignored_env_vars_uses_explicit_env_prefix_and_aliases(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {
        "SM_AI_API_KEY": "sk-secret",
        "sm_ai_model": "claude",
        "SM_AI_UNKNOWN": "1",
        "SM_AI_": "empty-suffix",
    }
    with caplog.at_level(logging.WARNING, logger="simple_module_core.settings.settings_base"):
        warned = warn_ignored_env_vars(_PrefixedDbSettings, environ=env)

    assert warned == ["SM_AI_API_KEY", "SM_AI_UNKNOWN", "sm_ai_model"]
    messages = [r.getMessage() for r in caplog.records]
    assert any("SM_AI_API_KEY" in m and "_PrefixedDbSettings.api_key" in m for m in messages)
    assert any("sm_ai_model" in m and "_PrefixedDbSettings.model_name" in m for m in messages)
    assert any("SM_AI_UNKNOWN" in m and "_PrefixedDbSettings" in m for m in messages)
    assert all("sk-secret" not in m for m in messages)


def test_warn_ignored_env_vars_handles_sm_prefixed_package_name(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {"SM_AI_PASSWORD": "x", "SM_SM_AI_BACKEND": "y"}
    with caplog.at_level(logging.WARNING, logger="simple_module_core.settings.settings_base"):
        warned = warn_ignored_env_vars(_Example, package="sm_ai", environ=env)

    assert warned == ["SM_AI_PASSWORD", "SM_SM_AI_BACKEND"]
    messages = [r.getMessage() for r in caplog.records]
    assert any("SM_AI_PASSWORD" in m and "sm_ai.password" in m for m in messages)
    assert any("SM_SM_AI_BACKEND" in m and "sm_ai.backend" in m for m in messages)


def test_warn_ignored_env_vars_skips_non_db_backed_and_unprefixed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {"SM_WORKER_BROKER_URL": "redis://prod/0", "PASSWORD": "bare"}
    with caplog.at_level(logging.WARNING, logger="simple_module_core.settings.settings_base"):
        assert warn_ignored_env_vars(_EnvBackedSettings, package="worker", environ=env) == []
        assert warn_ignored_env_vars(_Example, environ=env) == []
    assert caplog.records == []


def test_register_module_settings_warns_once_at_boot_not_on_reinstantiation(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("SM_PAGEBUILDER_ENABLED", "true")
    app = FastAPI()

    with caplog.at_level(logging.WARNING, logger="simple_module_core.settings.settings_base"):
        register_module_settings(app, "pagebuilder", _Example, lambda s: s)
        _Example()
        _Example(enabled=True)

    assert len(caplog.records) == 1
    msg = caplog.records[0].getMessage()
    assert "SM_PAGEBUILDER_ENABLED" in msg
    assert "pagebuilder.enabled" in msg


def test_warn_ignored_env_vars_skips_declared_consumed_env_vars(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from typing import ClassVar

    class _SeededDbSettings(DbBackedSettings):
        consumed_env_vars: ClassVar[frozenset[str]] = frozenset(
            {"SM_AUTH_CLIENT_SECRET", "SM_AUTH_BOOTSTRAP_EMAIL"}
        )
        client_secret: str = ""
        retries: int = 3

    env = {
        "SM_AUTH_CLIENT_SECRET": "live-secret",
        "sm_auth_bootstrap_email": "admin@example.com",
        "SM_AUTH_RETRIES": "9",
        "SM_AUTH_OBSOLETE": "1",
    }
    with caplog.at_level(logging.WARNING, logger="simple_module_core.settings.settings_base"):
        warned = warn_ignored_env_vars(_SeededDbSettings, package="auth", environ=env)

    assert warned == ["SM_AUTH_OBSOLETE", "SM_AUTH_RETRIES"]
    messages = [r.getMessage() for r in caplog.records]
    assert all("CLIENT_SECRET" not in m and "bootstrap_email" not in m.lower() for m in messages)
