"""``merge_host_settings(strict=False)`` and multi-pass lenient construction."""

from __future__ import annotations

import pytest
from pydantic import model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings
from simple_module_core.settings.stored_settings import RELATED_FIELDS_CTX, construct_leniently
from simple_module_hosting.config._preapp_config import (
    HostSettingsUnavailableError,
    merge_host_settings,
)
from simple_module_hosting.config.bootstrap_settings import BootstrapSettings


@pytest.fixture(autouse=True)
def _no_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SM_SECRET_KEY", raising=False)


def test_strict_false_builds_on_defaults_in_production_when_db_is_unreachable() -> None:
    bootstrap = BootstrapSettings(
        environment="production", database_url="postgresql+asyncpg://u:p@127.0.0.1:1/none"
    )
    with pytest.raises(HostSettingsUnavailableError):
        merge_host_settings(bootstrap)
    settings = merge_host_settings(bootstrap, strict=False)
    assert settings.secret_key


def test_openapi_commands_do_not_ask_for_strict_boot() -> None:
    import inspect

    from simple_module_cli.commands import openapi_cmd

    assert "strict=False" in inspect.getsource(openapi_cmd._build_app)


class _Pair(BaseSettings):
    a: int = 1
    b: int = 1

    @model_validator(mode="after")
    def _check(self) -> _Pair:
        if self.b > self.a:
            raise PydanticCustomError("pair", "b must not exceed a", {RELATED_FIELDS_CTX: ["b"]})
        return self


def test_lenient_construction_retries_until_valid() -> None:
    # ``a`` is invalid (type), and once it is dropped (a=1) the stored b=5
    # trips the cross-field rule too; the second pass drops it as well.
    built = construct_leniently(_Pair, {"a": "x", "b": 5})
    assert (built.a, built.b) == (1, 1)


def test_provision_secret_key_false_skips_secret_key_provisioning_in_production(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.config import _secret_key

    def fail_ensure(*args, **kwargs):
        raise AssertionError("ensure_secret_key must not be called")

    monkeypatch.setattr(_secret_key, "ensure_secret_key", fail_ensure)
    bootstrap = BootstrapSettings(
        _env_file=None,
        environment="production",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}",
    )
    merged = merge_host_settings(bootstrap, provision_secret_key=False)
    assert merged.environment == "production"
    assert merged._secret_key_ephemeral is False


@pytest.mark.parametrize("environment", ["production", "development"])
@pytest.mark.parametrize("raw_secret", ["", "   "])
def test_provision_secret_key_false_handles_blank_env_secret_key(
    tmp_path, monkeypatch: pytest.MonkeyPatch, environment: str, raw_secret: str
) -> None:
    from simple_module_hosting.config import _secret_key
    from simple_module_hosting.config.bootstrap_settings import PLACEHOLDER_SECRET_KEY

    def fail_ensure(*args, **kwargs):
        raise AssertionError("ensure_secret_key must not be called")

    monkeypatch.setattr(_secret_key, "ensure_secret_key", fail_ensure)
    monkeypatch.setenv("SM_SECRET_KEY", raw_secret)
    bootstrap = BootstrapSettings(
        _env_file=None,
        environment=environment,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}",
    )
    merged = merge_host_settings(bootstrap, provision_secret_key=False)
    assert merged.environment == environment
    assert merged.secret_key == PLACEHOLDER_SECRET_KEY
    assert merged._secret_key_ephemeral is False


def test_provision_secret_key_false_reuses_persisted_secret_when_env_blank(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.config import _secret_key
    from sqlalchemy import create_engine, text

    db_path = tmp_path / "persisted.db"
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE settings_setting ("
                    "key TEXT, value TEXT, value_type TEXT, scope TEXT, scope_id TEXT)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO settings_setting (key, value, value_type, scope, scope_id) "
                    "VALUES ('host.secret_key', 'persisted-worker-secret', 'string', 'system', '')"
                )
            )
    finally:
        engine.dispose()

    def fail_ensure(*args, **kwargs):
        raise AssertionError("ensure_secret_key must not be called")

    monkeypatch.setattr(_secret_key, "ensure_secret_key", fail_ensure)
    monkeypatch.setenv("SM_SECRET_KEY", "   ")
    bootstrap = BootstrapSettings(
        _env_file=None,
        environment="production",
        database_url=f"sqlite+aiosqlite:///{db_path}",
    )
    merged = merge_host_settings(bootstrap, provision_secret_key=False)
    assert merged.secret_key == "persisted-worker-secret"
    assert merged._secret_key_ephemeral is False
