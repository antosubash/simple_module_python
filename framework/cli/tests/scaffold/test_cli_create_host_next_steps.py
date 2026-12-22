"""``smpy create-host`` prints steps that end in a running app."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from simple_module_cli.cli import app
from typer.testing import CliRunner


def _create(tmp_path: Path, *args: str):
    target = tmp_path / "inv"
    result = CliRunner().invoke(app, ["create-host", "inv", "--dest", str(target), *args])
    assert result.exit_code == 0, result.output
    return target, result.output


def test_next_steps_use_make_and_the_project_venv(tmp_path: Path) -> None:
    _, output = _create(tmp_path, "--with", "Auth,Oidc,Settings,Permissions")
    steps = output.split("Next steps:")[1]
    lines = [line.strip() for line in steps.strip().splitlines()]
    assert lines[1:] == [
        "cp .env.example .env",
        "make install",
        'uv run smpy migrations new initial -m "initial schema"',
        "make migrate",
        "make dev",
    ]
    assert "python main.py" not in steps
    assert not re.search(r"^\s*alembic ", steps, re.M)  # bare alembic needs an active venv


def test_with_settings_is_declared_once(tmp_path: Path) -> None:
    target, _ = _create(tmp_path, "--with", "Auth,Oidc,Settings,Permissions")
    deps = tomllib.loads((target / "pyproject.toml").read_text())["project"]["dependencies"]
    settings = [d for d in deps if d.replace("-", "_").startswith("simple_module_settings")]
    assert len(settings) == 1
    assert any(d.startswith("simple_module_oidc") for d in deps)


@pytest.mark.parametrize("has_cli", [True, False])
def test_module_next_steps_mention_cli_schema_only_with_a_project_cli(has_cli, capsys) -> None:
    from simple_module_cli.cli import _echo_app_next_steps

    _echo_app_next_steps("orders", has_cli=has_cli)
    assert ("make cli-schema" in capsys.readouterr().out) is has_cli
