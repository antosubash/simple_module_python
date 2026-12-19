"""Tests for ``simple_module_hosting.boot.host.configure_default_workers``."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(
    ("development", "database_url", "override", "expected"),
    [
        (False, "sqlite+aiosqlite:///./app.db", None, "1"),
        (False, "sqlite+aiosqlite:///./app.db", "2", "2"),
        (False, "postgresql+asyncpg://localhost/app", None, "2"),
        (False, "postgresql+asyncpg://localhost/app", "1", "1"),
        (True, "sqlite+aiosqlite:///./app.db", None, None),
        (True, "postgresql+asyncpg://localhost/app", None, None),
    ],
)
def test_configure_default_workers(
    monkeypatch: pytest.MonkeyPatch,
    development: bool,
    database_url: str,
    override: str | None,
    expected: str | None,
) -> None:
    from simple_module_hosting.boot.host import configure_default_workers

    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    if override is not None:
        monkeypatch.setenv("WEB_CONCURRENCY", override)
    fake_app = SimpleNamespace(
        state=SimpleNamespace(
            sm=SimpleNamespace(
                settings=SimpleNamespace(is_development=development, database_url=database_url)
            )
        )
    )
    configure_default_workers(fake_app)  # type: ignore[arg-type]
    assert os.getenv("WEB_CONCURRENCY") == expected
