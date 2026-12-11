"""Shared opt-in fixtures for worker principal, directory, and membership tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from background_tasks.worker import principals
from fastapi import FastAPI
from simple_module_hosting.config import _secret_key


def seed_host_settings_db(db_path: Path, rows: list[tuple[str, str, str]]) -> str:
    """Create ``settings_setting``, insert system-scope rows, and return the async URL."""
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


@pytest.fixture
def isolate_principals(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_host_settings", "_app_registry", "_cached_registry", "_revision"):
        monkeypatch.setattr(principals, name, getattr(principals, name))


@pytest.fixture
def forbid_app_and_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_app(*_args, **_kwargs):
        raise AssertionError("FastAPI must not be instantiated by worker principal helpers")

    def fail_secret(*_args, **_kwargs):
        raise AssertionError("ensure_secret_key must not be called by worker principal helpers")

    monkeypatch.setattr(FastAPI, "__init__", fail_app)
    monkeypatch.setattr(_secret_key, "ensure_secret_key", fail_secret)
