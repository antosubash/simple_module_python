"""Tests for the smpy users CLI (users.cli).

Strategy: monkeypatch ``users.core.bootstrap.create_admin`` so tests do not need
a real database.  This avoids the complexity of standing up a schema-stamped
SQLite engine inside the same process as the CLI runner and keeps the tests
fast and reliable.

The monkeypatching approach was chosen over a full CLI integration test
because the CLI creates its own engine + session (by design — it is safe to
run while the web app is down), which makes in-process schema setup fragile
when using ``aiosqlite`` with ``typer.testing.CliRunner``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from typer.testing import CliRunner
from users.cli import app

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_result(*, created: bool, email: str = "a@b.test") -> object:
    """Build a fake CreateAdminResult-like object."""
    user = SimpleNamespace(id=uuid.uuid4(), email=email)

    @dataclass
    class _Result:
        user: object
        created: bool

    return _Result(user=user, created=created)


runner = CliRunner()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_create_admin_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """``create-admin`` with valid args creates the admin (exit 0)."""
    mock_result = _make_result(created=True)

    async def _fake_create_admin(session, *, email, password, full_name=None, force=False):
        return mock_result

    with (
        patch("users.cli.create_admin", side_effect=_fake_create_admin),
        patch("users.cli.Settings") as mock_settings_cls,
        patch("users.cli.create_async_engine") as mock_engine,
        patch("users.cli.async_sessionmaker") as mock_factory,
    ):
        # Wire up the mocks so the async context manager works
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)
        mock_factory.return_value.return_value = mock_session

        mock_engine_instance = AsyncMock()
        mock_engine_instance.dispose = AsyncMock()
        mock_engine.return_value = mock_engine_instance

        mock_settings_cls.return_value = SimpleNamespace(
            database_url="sqlite+aiosqlite:///:memory:"
        )

        result = runner.invoke(
            app,
            ["create-admin", "--email", "a@b.test", "--password", "secret12"],
        )

    assert result.exit_code == 0
    assert "Created admin a@b.test" in result.output


def test_create_admin_already_exists_no_force(monkeypatch: pytest.MonkeyPatch) -> None:
    """Second invocation without --force exits 1 with 'already exists' message."""
    mock_result = _make_result(created=False)

    async def _fake_create_admin(session, *, email, password, full_name=None, force=False):
        return mock_result

    with (
        patch("users.cli.create_admin", side_effect=_fake_create_admin),
        patch("users.cli.Settings") as mock_settings_cls,
        patch("users.cli.create_async_engine") as mock_engine,
        patch("users.cli.async_sessionmaker") as mock_factory,
    ):
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)
        mock_factory.return_value.return_value = mock_session

        mock_engine_instance = AsyncMock()
        mock_engine_instance.dispose = AsyncMock()
        mock_engine.return_value = mock_engine_instance

        mock_settings_cls.return_value = SimpleNamespace(
            database_url="sqlite+aiosqlite:///:memory:"
        )

        result = runner.invoke(
            app,
            ["create-admin", "--email", "a@b.test", "--password", "secret12"],
        )

    assert result.exit_code == 1
    assert "already exists" in result.output


def test_create_admin_force_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """With --force, second invocation updates the admin (exit 0)."""
    mock_result = _make_result(created=False)

    async def _fake_create_admin(session, *, email, password, full_name=None, force=False):
        assert force is True
        return mock_result

    with (
        patch("users.cli.create_admin", side_effect=_fake_create_admin),
        patch("users.cli.Settings") as mock_settings_cls,
        patch("users.cli.create_async_engine") as mock_engine,
        patch("users.cli.async_sessionmaker") as mock_factory,
    ):
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)
        mock_factory.return_value.return_value = mock_session

        mock_engine_instance = AsyncMock()
        mock_engine_instance.dispose = AsyncMock()
        mock_engine.return_value = mock_engine_instance

        mock_settings_cls.return_value = SimpleNamespace(
            database_url="sqlite+aiosqlite:///:memory:"
        )

        result = runner.invoke(
            app,
            ["create-admin", "--email", "a@b.test", "--password", "newpass", "--force"],
        )

    assert result.exit_code == 0
    assert "Updated admin a@b.test" in result.output


def test_create_admin_missing_email() -> None:
    """Invoking create-admin without --email fails with usage error (exit != 0)."""
    result = runner.invoke(app, ["create-admin", "--password", "secret"])
    assert result.exit_code != 0


def test_app_help() -> None:
    """``smpy users --help`` shows the top-level help text and lists create-admin."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "create-admin" in result.output


def test_create_admin_help_does_not_mark_the_prompted_password_required() -> None:
    """The password is prompted for, so ``--help`` must not call it required."""
    import re

    result = runner.invoke(app, ["create-admin", "--help"], terminal_width=200)
    assert result.exit_code == 0
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)  # CI runners force colours
    text = re.sub(r"\s+", " ", plain)
    password_help = text[text.index("--password") : text.index("--full-name")]
    assert "required" not in password_help
    assert "Prompted for" in password_help
    assert re.search(r"--email.*required", text)  # email genuinely is


def test_create_admin_prompts_for_a_missing_password() -> None:
    seen: dict[str, str] = {}

    async def _fake_create_admin(session, *, email, password, full_name=None, force=False):
        seen["password"] = password
        return _make_result(created=True)

    with (
        patch("users.cli.create_admin", side_effect=_fake_create_admin),
        patch("users.cli.Settings") as settings_cls,
        patch("users.cli.create_async_engine") as engine,
        patch("users.cli.async_sessionmaker") as factory,
    ):
        session = AsyncMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=False)
        factory.return_value.return_value = session
        engine.return_value = AsyncMock()
        settings_cls.return_value = SimpleNamespace(database_url="sqlite+aiosqlite:///:memory:")
        result = runner.invoke(app, ["create-admin", "--email", "a@b.test"], input="typed-secret\n")

    assert result.exit_code == 0, result.output
    assert seen["password"] == "typed-secret"
