"""Worker-side user directory and tenant membership accessors without a FastAPI app (#1396)."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from background_tasks import worker_user_directory
from background_tasks.worker import principals
from simple_module_core.access.principals import PrincipalRegistry
from simple_module_core.access.user_directory import NullUserDirectory
from simple_module_db import init_db
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

pytestmark = pytest.mark.usefixtures("isolate_principals")


def _seed_host_settings_db(db_path: Path, rows: list[tuple[str, str, str]]) -> str:
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE settings_setting (id INTEGER PRIMARY KEY, scope TEXT NOT NULL, "
        "scope_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, "
        "value_type TEXT NOT NULL, UNIQUE (scope, scope_id, key))"
    )
    conn.executemany(
        "INSERT INTO settings_setting (scope, scope_id, key, value, value_type) "
        "VALUES ('system', '', ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()
    return f"sqlite+aiosqlite:///{db_path}"


async def test_worker_user_directory_resolves_users_without_app(
    settings, tmp_path, forbid_app_and_secret_key
) -> None:
    from users.models import User

    path = tmp_path / "users.db"
    engine = create_engine(f"sqlite:///{path}")
    active_id = uuid.uuid4()
    disabled_id = uuid.uuid4()
    unverified_id = uuid.uuid4()
    try:
        User.metadata.create_all(engine)
        with Session(engine) as sync_db:
            sync_db.add_all(
                [
                    User(
                        id=active_id,
                        email="alice@example.com",
                        full_name="Alice Example",
                        hashed_password="x",
                        is_active=True,
                        is_verified=True,
                    ),
                    User(
                        id=disabled_id,
                        email="bob@example.com",
                        full_name="Bob Disabled",
                        hashed_password="x",
                        is_active=True,
                        is_verified=True,
                        disabled_at=datetime.now(UTC),
                    ),
                    User(
                        id=unverified_id,
                        email="carol@example.com",
                        hashed_password="x",
                        is_active=True,
                        is_verified=False,
                    ),
                ]
            )
            sync_db.commit()
    finally:
        engine.dispose()

    settings.modules_enabled = ["Auth", "Users"]
    principals.configure_principals(settings)

    directory = worker_user_directory()
    state = init_db(f"sqlite+aiosqlite:///{path}")
    try:
        async with state.session_factory() as db:
            found = await directory.get_many(
                db, [str(active_id), str(disabled_id), str(unverified_id), "missing"]
            )
    finally:
        await state.engine.dispose()

    assert set(found) == {str(active_id), str(disabled_id), str(unverified_id)}
    assert found[str(active_id)].email == "alice@example.com"
    assert found[str(active_id)].full_name == "Alice Example"
    assert found[str(active_id)].is_active is True
    assert found[str(active_id)].email_verified is True

    assert found[str(disabled_id)].email == "bob@example.com"
    assert found[str(disabled_id)].is_active is False

    assert found[str(unverified_id)].email == "carol@example.com"
    assert found[str(unverified_id)].is_active is True
    assert found[str(unverified_id)].email_verified is False


@pytest.mark.parametrize(
    ("auth_provider", "modules_enabled", "expected_cls_name"),
    [
        ("keycloak", ["Auth", "Keycloak"], "KeycloakDirectory"),
        ("oidc", ["Auth", "Oidc"], "OidcDirectory"),
        ("users", ["Auth"], "NullUserDirectory"),
    ],
)
def test_worker_user_directory_selects_configured_provider(
    settings,
    forbid_app_and_secret_key,
    auth_provider: str,
    modules_enabled: list[str],
    expected_cls_name: str,
) -> None:
    settings.auth_provider = auth_provider
    settings.modules_enabled = modules_enabled
    principals.configure_principals(settings)

    directory = worker_user_directory()
    assert type(directory).__name__ == expected_cls_name
    if expected_cls_name == "NullUserDirectory":
        assert isinstance(directory, NullUserDirectory)


def test_worker_user_directory_hydrates_from_db_without_secret_key_in_production(
    tmp_path, monkeypatch: pytest.MonkeyPatch, forbid_app_and_secret_key
) -> None:
    db_url = _seed_host_settings_db(
        tmp_path / "hydrated.db",
        [("host.auth_provider", "oidc", "string")],
    )

    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    monkeypatch.setenv("SM_DATABASE_URL", db_url)
    monkeypatch.setenv("SM_MODULES_ENABLED", '["Auth", "Users", "Oidc"]')
    monkeypatch.delenv("SM_SECRET_KEY", raising=False)
    monkeypatch.delenv("SM_AUTH_PROVIDER", raising=False)
    principals.configure_principals(None)

    directory = worker_user_directory()
    assert type(directory).__name__ == "OidcDirectory"


def test_worker_user_directory_caches_until_reconfigured(
    settings, monkeypatch: pytest.MonkeyPatch, forbid_app_and_secret_key
) -> None:
    calls = 0
    real_discover = principals.discover_modules

    def counting_discover(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_discover(*args, **kwargs)

    monkeypatch.setattr(principals, "discover_modules", counting_discover)
    settings.modules_enabled = ["Auth", "Users"]
    principals.configure_principals(settings)

    first = worker_user_directory()
    second = worker_user_directory()
    assert first is second
    assert calls == 1

    principals.configure_principals(
        settings.model_copy(update={"modules_enabled": ["Auth", "Oidc"], "auth_provider": "oidc"})
    )
    third = worker_user_directory()
    assert third is not first
    assert type(third).__name__ == "OidcDirectory"
    assert calls == 2


def test_worker_principal_registry_concurrent_cold_lookup_returns_single_instance(
    settings, monkeypatch: pytest.MonkeyPatch, forbid_app_and_secret_key
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered = Event()
    release = Event()
    builds = 0

    def slow_build(*_args, **_kwargs):
        nonlocal builds
        builds += 1
        entered.set()
        release.wait(timeout=5)
        return PrincipalRegistry()

    monkeypatch.setattr(principals, "discover_modules", lambda **_kw: [])
    monkeypatch.setattr(principals, "select_auth_provider", lambda *_a, **_kw: [])
    monkeypatch.setattr(principals, "topological_sort", lambda *_a, **_kw: [])
    monkeypatch.setattr(principals, "build_principal_registry", slow_build)
    principals.configure_principals(settings)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(principals.worker_principal_registry)
        assert entered.wait(timeout=5)
        f2 = pool.submit(principals.worker_principal_registry)
        release.set()
        first, second = f1.result(), f2.result()

    assert builds == 1
    assert first is second
    assert first is principals.worker_principal_registry()


def test_worker_principal_registry_does_not_cache_unavailable_db_fallback(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    forbid_app_and_secret_key,
) -> None:
    path = tmp_path / "recovering.db"
    monkeypatch.setenv("SM_ENVIRONMENT", "development")
    monkeypatch.setenv("SM_MODULES_ENABLED", '["Auth", "Users", "Oidc"]')
    monkeypatch.delenv("SM_AUTH_PROVIDER", raising=False)
    principals.configure_principals(None)

    # Connection/query error logs a warning and skips caching.
    monkeypatch.setenv("SM_DATABASE_URL", "invalid://bad-url")
    with caplog.at_level("WARNING", logger="background_tasks.worker.principals"):
        first_err = worker_user_directory()
    assert type(first_err).__name__ == "UsersDirectory"
    assert any("skipping cache" in rec.message for rec in caplog.records)

    # Missing table also logs a warning and skips caching.
    caplog.clear()
    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    with caplog.at_level("WARNING", logger="background_tasks.worker.principals"):
        first = worker_user_directory()
    assert type(first).__name__ == "UsersDirectory"
    assert any("skipping cache" in rec.message for rec in caplog.records)

    _seed_host_settings_db(path, [("host.auth_provider", "oidc", "string")])
    second = worker_user_directory()
    assert type(second).__name__ == "OidcDirectory"
    assert worker_user_directory() is second


def test_worker_principal_registry_retries_when_reconfigured_mid_build(
    settings, monkeypatch: pytest.MonkeyPatch, forbid_app_and_secret_key
) -> None:
    calls = 0
    second_settings = settings.model_copy(update={"auth_provider": "oidc"})

    def build_and_reconfigure(_modules, current_settings):
        nonlocal calls
        calls += 1
        if calls == 1:
            principals.configure_principals(second_settings)
        return PrincipalRegistry(default_tenant=current_settings.auth_provider)

    monkeypatch.setattr(principals, "discover_modules", lambda **_kw: [])
    monkeypatch.setattr(principals, "select_auth_provider", lambda *_a, **_kw: [])
    monkeypatch.setattr(principals, "topological_sort", lambda *_a, **_kw: [])
    monkeypatch.setattr(principals, "build_principal_registry", build_and_reconfigure)
    principals.configure_principals(settings)

    reg = principals.worker_principal_registry()
    assert calls == 2
    assert reg.default_tenant == "oidc"
    assert principals.worker_principal_registry() is reg
