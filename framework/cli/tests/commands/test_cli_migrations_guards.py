"""``smpy migrations new|autogenerate`` say what to run instead of failing raw."""

from __future__ import annotations

import sys

import pytest
from simple_module_cli.cli import app
from simple_module_cli.commands import migrations_cmd
from simple_module_cli.migrations import _revision_support
from typer.testing import CliRunner

_BEHIND = {"up_to_date": False, "status": "uninitialized", "pending_heads": ["local", "orders"]}
_CURRENT = {"up_to_date": True, "status": "up_to_date", "pending_heads": []}


@pytest.fixture
def real_check(alembic_host, monkeypatch):
    """``alembic_host`` with the real "database is behind" pre-flight restored."""
    monkeypatch.setattr(
        migrations_cmd, "database_behind_message", _revision_support.database_behind_message
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        migrations_cmd, "_default_exec_runner", lambda cmd, cwd: calls.append(cmd) or 0
    )
    return alembic_host, calls


def _status(monkeypatch, payload):
    monkeypatch.setattr(
        _revision_support, "collect_migration_status", lambda config=None: (0, payload)
    )


def test_new_tells_you_to_migrate_when_database_is_behind(real_check, monkeypatch):
    _, calls = real_check
    _status(monkeypatch, _BEHIND)
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 1
    assert "make migrate" in result.output
    assert "2 head(s)" in result.output
    assert "Target database" not in result.output
    assert calls == []


def test_new_points_at_status_when_migrating_would_not_help(real_check, monkeypatch):
    _, calls = real_check
    _status(monkeypatch, {"up_to_date": False, "status": "diverged", "pending_heads": []})
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 1
    assert "smpy migrations status" in result.output
    assert "make migrate" not in result.output
    assert calls == []


def test_new_runs_when_database_is_current(real_check, monkeypatch):
    _, calls = real_check
    _status(monkeypatch, _CURRENT)
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    assert len(calls) == 1


def test_new_leaves_unreadable_status_to_alembic(real_check, monkeypatch):
    _, calls = real_check
    monkeypatch.setattr(
        _revision_support, "collect_migration_status", lambda config=None: (1, {"error": "x"})
    )
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    assert len(calls) == 1


@pytest.mark.parametrize("command", ["new", "autogenerate"])
def test_outside_the_project_venv_says_to_use_uv_run(alembic_host, monkeypatch, command):
    monkeypatch.setitem(sys.modules, "alembic.config", None)  # makes the import fail
    args = ["migrations", command, *(["orders"] if command == "new" else []), "-m", "x"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert f"uv run smpy migrations {command}" in result.output
    assert "Invalid value" not in result.output


def _two_heads(versions, *, labelled: bool):
    (versions / "initial.py").write_text(
        "revision = 'init1'\ndown_revision = None\n"
        f"branch_labels = {('initial',) if labelled else None!r}\n"
    )
    (versions / "notes.py").write_text(
        "revision = 'notes1'\ndown_revision = None\nbranch_labels = ('notes',)\n"
    )
    (versions / "local.py").unlink()


def test_autogenerate_single_head_needs_no_head_flag(real_check, monkeypatch):
    _, calls = real_check
    _status(monkeypatch, _CURRENT)
    result = CliRunner().invoke(app, ["migrations", "autogenerate", "-m", "upgrade framework"])
    assert result.exit_code == 0, result.output
    assert "--head" not in calls[0] and "--depends-on" not in calls[0]
    assert calls[0][-1] == "upgrade framework"


def test_autogenerate_with_several_heads_attaches_to_initial(real_check, monkeypatch):
    (_, versions), calls = real_check
    _two_heads(versions, labelled=True)
    _status(monkeypatch, _CURRENT)
    result = CliRunner().invoke(app, ["migrations", "autogenerate", "-m", "upgrade framework"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]
    assert cmd[cmd.index("--head") + 1] == "initial@head"
    # The other branch must run first on an empty database: this revision may alter its tables.
    assert cmd[cmd.index("--depends-on") + 1] == "notes1"
    assert "--branch-label" not in cmd  # unscoped: not a module-rooted revision


def test_autogenerate_several_heads_without_initial_asks_for_head(real_check, monkeypatch):
    (_, versions), calls = real_check
    _two_heads(versions, labelled=False)
    _status(monkeypatch, _CURRENT)
    result = CliRunner().invoke(app, ["migrations", "autogenerate", "-m", "x"])
    assert result.exit_code == 1
    assert "--head" in result.output and "notes1" in result.output
    assert calls == []
    explicit = CliRunner().invoke(
        app, ["migrations", "autogenerate", "-m", "x", "--head", "notes@head"]
    )
    assert explicit.exit_code == 0, explicit.output
    assert calls[0][calls[0].index("--head") + 1] == "notes@head"
    assert calls[0][calls[0].index("--depends-on") + 1] == "init1"


def test_autogenerate_refuses_while_database_is_behind(real_check, monkeypatch):
    _, calls = real_check
    _status(monkeypatch, _BEHIND)
    result = CliRunner().invoke(app, ["migrations", "autogenerate", "-m", "x"])
    assert result.exit_code == 1
    assert "make migrate" in result.output
    assert calls == []


def test_autogenerate_reports_an_empty_revision_as_deletable(real_check, monkeypatch):
    (_, versions), _ = real_check
    _status(monkeypatch, _CURRENT)

    def write_empty(cmd, cwd):
        (versions / "abc_upgrade.py").write_text(
            "revision = 'abc'\ndown_revision = 'local'\n"
            "def upgrade() -> None:\n    pass\n\ndef downgrade() -> None:\n    pass\n"
        )
        return 0

    monkeypatch.setattr(migrations_cmd, "_default_exec_runner", write_empty)
    result = CliRunner().invoke(app, ["migrations", "autogenerate", "-m", "x"])
    assert result.exit_code == 0, result.output
    assert "abc_upgrade.py is empty" in result.output


def test_autogenerate_keeps_quiet_about_a_real_revision(real_check, monkeypatch):
    (_, versions), _ = real_check
    _status(monkeypatch, _CURRENT)

    def write_real(cmd, cwd):
        (versions / "abc_upgrade.py").write_text(
            "revision = 'abc'\ndown_revision = 'local'\n"
            "def upgrade() -> None:\n    op.add_column('t', None)\n\n"
            "def downgrade() -> None:\n    pass\n"
        )
        return 0

    monkeypatch.setattr(migrations_cmd, "_default_exec_runner", write_real)
    result = CliRunner().invoke(app, ["migrations", "autogenerate", "-m", "x"])
    assert result.exit_code == 0 and "empty" not in result.output
