"""Settings scaffolding is opt-in and both variants remain usable (#981)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from simple_module_cli.cli import app
from simple_module_cli.scaffold.scaffolding import create_module
from typer.testing import CliRunner

from framework.cli.tests.scaffold.test_scaffold_lint_tooling import _ruff


@pytest.mark.parametrize("with_settings", [False, True])
def test_settings_are_optional(tmp_path, with_settings):
    dest = create_module(
        tmp_path / "workspace",
        "settings_probe",
        with_settings=with_settings,
        standalone=False,
        framework_repo=False,
    )
    fw_dest = create_module(
        tmp_path / "framework_repo",
        "settings_probe",
        with_settings=with_settings,
        standalone=False,
        framework_repo=True,
    )
    for root in (dest, fw_dest):
        package = root / "settings_probe"
        for name in ("settings.py", "services.py"):
            assert (package / "core" / name).exists() is with_settings
    # core/ and tests/core/ are identical between workspace and framework_repo,
    # so run ruff + diagnostics on both roots and run the nested pytest once.
    for sub in ("settings_probe/core", "tests/core"):
        ws_files = {
            p.relative_to(dest / sub).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted((dest / sub).rglob("*.py"))
        }
        fw_files = {
            p.relative_to(fw_dest / sub).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted((fw_dest / sub).rglob("*.py"))
        }
        assert fw_files == ws_files

    check = subprocess.run(
        [_ruff(), "check", str(dest), str(fw_dest)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert check.returncode == 0, check.stdout
    for root in (dest, fw_dest):
        check = subprocess.run(
            [
                sys.executable,
                "-c",
                "\n".join(
                    [
                        "from fastapi import FastAPI",
                        "from settings_probe.module import SettingsProbeModule",
                        "from simple_module_core.diagnostics import run_diagnostics",
                        "from simple_module_hosting.config._settings_registration import "
                        "check_settings_registration",
                        "app = FastAPI()",
                        "module = SettingsProbeModule()",
                        f"assert ('register_settings' in type(module).__dict__) is {with_settings}",
                        "module.register_settings(app)",
                        f"assert hasattr(app.state, 'settings_probe') is {with_settings}",
                        "assert not check_settings_registration(app, [module])",
                        "from users.module import UsersModule",
                        "from auth.module import AuthModule",
                        "findings = run_diagnostics([AuthModule(), UsersModule(), module])",
                        "assert not findings, findings",
                    ]
                ),
            ],
            env={**os.environ, "PYTHONPATH": str(root)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert check.returncode == 0, f"{root.name}: {check.stderr}"

    check = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/core",
            "-q",
            "-c",
            str(Path(__file__).resolve().parents[4] / "pyproject.toml"),
        ],
        cwd=dest,
        env={**os.environ, "PYTHONPATH": str(dest)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert check.returncode == 0, check.stdout + check.stderr


@pytest.mark.parametrize("flags", [[], ["--with-settings"]])
def test_cli_settings_option(tmp_path, flags):
    dest = tmp_path / "module"
    result = CliRunner().invoke(app, ["create-module", "probe", "--dest", str(dest), *flags])
    assert result.exit_code == 0, result.output
    assert (dest / "probe/core/settings.py").exists() is bool(flags)
