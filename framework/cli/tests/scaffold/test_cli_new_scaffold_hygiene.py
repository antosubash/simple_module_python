"""A fresh scaffold passes its own gates and does not commit runtime files."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from simple_module_cli.cli import app
from typer.testing import CliRunner


def _new(tmp_path: Path, *args: str) -> Path:
    target = tmp_path / "demo"
    result = CliRunner().invoke(
        app, ["new", "demo", "--yes", "--no-install", "--dest", str(target), *args]
    )
    assert result.exit_code == 0, result.output
    return target


@pytest.mark.parametrize("flat", [True, False])
def test_gitignore_covers_sqlite_sidecars_and_uploads(tmp_path: Path, flat: bool) -> None:
    target = _new(tmp_path, *(["--flat"] if flat else []))
    lines = (target / ".gitignore").read_text().splitlines()
    for pattern in ("*.db", "*.db-wal", "*.db-shm", "uploads/"):
        assert pattern in lines


def test_flat_scaffold_ships_a_smoke_test_so_make_test_collects_something(tmp_path: Path) -> None:
    target = _new(tmp_path, "--flat")
    smoke = (target / "tests" / "test_smoke.py").read_text()
    assert "def test_app_builds_with_its_modules(settings)" in smoke
    compile(smoke, "test_smoke.py", "exec")


def test_workspace_scaffold_has_no_extra_root_tests_dir(tmp_path: Path) -> None:
    assert not (_new(tmp_path) / "tests").exists()  # modules/hello ships the tests


def test_flat_ty_skips_the_separate_cli_project(tmp_path: Path) -> None:
    target = _new(tmp_path, "--flat")
    config = tomllib.loads((target / "pyproject.toml").read_text())
    assert config["tool"]["ty"]["src"]["exclude"] == ["cli"]
    assert "rules" in config["tool"]["ty"]  # existing rules kept


def test_flat_without_cli_does_not_exclude_it(tmp_path: Path) -> None:
    target = _new(tmp_path, "--flat", "--no-cli")
    config = tomllib.loads((target / "pyproject.toml").read_text())
    assert "src" not in config["tool"]["ty"]


def test_no_sample_leaves_modules_empty_and_unwired(tmp_path: Path) -> None:
    target = _new(tmp_path, "--no-sample")
    assert sorted(p.name for p in (target / "modules").iterdir()) == [".gitkeep"]
    host = (target / "host" / "pyproject.toml").read_text()
    assert "simple_module_hello" not in host
    assert "hello" not in (target / "README.md").read_text()
    config = tomllib.loads(host)
    assert "simple_module_hello" not in config.get("tool", {}).get("uv", {}).get("sources", {})
    # Nothing else would be collected, and pytest exits 5 for that.
    assert (target / "tests" / "test_smoke.py").is_file()


def test_sample_is_the_default(tmp_path: Path) -> None:
    target = _new(tmp_path)
    assert (target / "modules" / "hello").is_dir()
    assert "simple_module_hello" in (target / "host" / "pyproject.toml").read_text()


def test_no_sample_is_harmless_with_flat(tmp_path: Path) -> None:
    target = _new(tmp_path, "--flat", "--no-sample")
    assert not (target / "modules").exists()


@pytest.mark.parametrize("flat", [True, False])
def test_tests_follow_the_apps_tenancy(tmp_path: Path, flat: bool) -> None:
    layout = ["--flat"] if flat else []
    off = _new(tmp_path / "off", *layout)
    on = _new(tmp_path / "on", *layout, "--tenancy")

    def ini(root: Path) -> dict:
        return tomllib.loads((root / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]

    assert ini(off)["sm_test_multi_tenant"] is False
    assert ini(off)["asyncio_mode"] == "auto"  # the rest of the table is kept
    assert "sm_test_multi_tenant" not in ini(on)
    if not flat:
        host = tomllib.loads((off / "host" / "pyproject.toml").read_text())
        assert host["tool"]["pytest"]["ini_options"]["sm_test_multi_tenant"] is False


def test_removing_a_module_recipe_matches_the_scaffold(tmp_path: Path) -> None:
    """docs/guide/project-structure.md "Removing a module" edits exactly these places."""
    target = _new(tmp_path)
    host = tomllib.loads((target / "host" / "pyproject.toml").read_text())
    assert "simple_module_hello" in host["project"]["dependencies"]
    assert host["tool"]["uv"]["sources"]["simple_module_hello"] == {"workspace": True}
    assert (target / "modules" / "hello").is_dir()
    docs = (Path(__file__).resolve().parents[4] / "docs/guide/project-structure.md").read_text()
    section = docs.split("## Removing a module")[1].split("\n## ")[0]
    for step in (
        "[tool.uv.sources.simple_module_hello]",
        "gen-i18n --allow-removals",
        "initial@head",
        "--no-sample",
    ):
        assert step in section
