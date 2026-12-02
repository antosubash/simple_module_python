"""Tests for the root `smpy --version` / `-V` option (GH #1347)."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path

import pytest
from simple_module_cli import cli as cli_mod
from simple_module_cli.cli import app
from simple_module_cli.sources.pins import PLACEHOLDER_VERSION, resolve_framework_version
from typer.testing import CliRunner


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_option_prints_installed_version(flag: str, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, [flag])
    assert result.exit_code == 0
    assert result.stdout == f"smpy {resolve_framework_version()}\n"


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_option_has_no_project_mismatch_side_effect(flag: str, monkeypatch) -> None:
    monkeypatch.setattr(cli_mod, "resolve_framework_version", lambda: "0.0.51")

    called = False

    def _fail_if_called(*_args, **_kwargs) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(cli_mod, "warn_if_not_the_apps_cli", _fail_if_called)

    result = CliRunner().invoke(app, [flag])
    assert result.exit_code == 0
    assert result.stdout == "smpy 0.0.51\n"
    assert not called


def test_version_option_falls_back_when_package_not_found(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    def _missing(dist_name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(dist_name)

    monkeypatch.setattr(importlib.metadata, "version", _missing)

    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout == f"smpy {PLACEHOLDER_VERSION}\n"


def test_help_documents_version_option() -> None:
    runner = CliRunner(env={"COLUMNS": "200", "NO_COLOR": "1", "TERM": "dumb"})
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "--version" in result.stdout
    assert "-V" in result.stdout
