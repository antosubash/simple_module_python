"""A module scaffolded for its own repo passes its own CI from the first commit."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
import yaml
from simple_module_cli.scaffold.scaffolding import create_module

from framework.cli.tests.scaffold.test_scaffold_lint_tooling import _ruff


@pytest.fixture
def module(tmp_path: Path) -> Path:
    return create_module(tmp_path / "stock", "stock", standalone=True)


def _run(cmd: list[str], cwd: Path, **env: str) -> str:
    base = {k: v for k, v in os.environ.items() if k != "SM_PROJECT_ROOT"}
    done = subprocess.run(cmd, cwd=cwd, env=base | env, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_its_tests_pass_without_a_host(module: Path, tmp_path: Path) -> None:
    info = tmp_path / "shim" / "simple_module_stock-0.1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: simple_module_stock\nVersion: 0.1.0\n"
    )
    (info / "entry_points.txt").write_text("[simple_module]\nstock = stock.module:StockModule\n")
    out = _run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        module,
        PYTHONPATH=os.pathsep.join([str(module), str(info.parent)]),
    )
    assert " passed" in out
    assert "skipped" not in out


def test_its_lint_step_passes(module: Path) -> None:
    _run([_ruff(), "check", "."], module)
    _run([_ruff(), "format", "--check", "."], module)


def test_uv_build_ships_code_and_prebuilt_assets(module: Path) -> None:
    """`uv build` makes the wheel from the sdist, which must hold the assets too."""
    bundle = module / "stock/static/dist/index.js"
    bundle.parent.mkdir(parents=True)
    bundle.write_text("1")
    _run(["uv", "build", "-q"], module)
    (wheel,) = (module / "dist").glob("*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    assert {"stock/module.py", "stock/pages/Browse.tsx", "stock/static/dist/index.js"} <= set(names)


def test_only_the_publish_job_may_publish(module: Path) -> None:
    text = (module / ".github/workflows/publish.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(text)["jobs"]
    assert "id-token" not in jobs["build"]["permissions"]
    assert jobs["publish"]["permissions"] == {"id-token": "write"}
    assert not any("run" in step for step in jobs["publish"]["steps"])


def test_a_module_inside_an_app_keeps_the_apps_tooling(tmp_path: Path) -> None:
    dest = create_module(tmp_path / "stock", "stock", standalone=False)
    data = tomllib.loads((dest / "pyproject.toml").read_text(encoding="utf-8"))
    assert set(data["tool"]) == {"hatch"}
    assert not any("users" in d for d in data["project"]["optional-dependencies"]["dev"])
