"""A fresh scaffold passes its own gates and does not commit runtime files."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest


@pytest.mark.parametrize("flat", [True, False])
def test_gitignore_covers_sqlite_sidecars_and_uploads(new_app, flat: bool) -> None:
    target = new_app(*(["--flat"] if flat else []))[0]
    lines = (target / ".gitignore").read_text().splitlines()
    for pattern in ("*.db", "*.db-wal", "*.db-shm", "uploads/"):
        assert pattern in lines


def test_flat_scaffold_ships_a_smoke_test_so_make_test_collects_something(new_app) -> None:
    target = new_app("--flat")[0]
    smoke = (target / "tests" / "test_smoke.py").read_text()
    assert "def test_app_builds_with_its_modules(settings)" in smoke
    compile(smoke, "test_smoke.py", "exec")


def test_workspace_scaffold_has_no_extra_root_tests_dir(new_app) -> None:
    assert not (new_app()[0] / "tests").exists()  # modules/hello ships the tests


def test_flat_ty_skips_the_separate_cli_project(new_app) -> None:
    target = new_app("--flat")[0]
    config = tomllib.loads((target / "pyproject.toml").read_text())
    assert config["tool"]["ty"]["src"]["exclude"] == ["cli"]
    assert "rules" in config["tool"]["ty"]  # existing rules kept


def test_flat_without_cli_does_not_exclude_it(new_app) -> None:
    target = new_app("--flat", "--no-cli")[0]
    config = tomllib.loads((target / "pyproject.toml").read_text())
    assert "src" not in config["tool"]["ty"]


def test_no_sample_leaves_modules_empty_and_unwired(new_app) -> None:
    target = new_app("--no-sample")[0]
    assert sorted(p.name for p in (target / "modules").iterdir()) == [".gitkeep"]
    host = (target / "host" / "pyproject.toml").read_text()
    assert "simple_module_hello" not in host
    assert "hello" not in (target / "README.md").read_text()
    config = tomllib.loads(host)
    assert "simple_module_hello" not in config.get("tool", {}).get("uv", {}).get("sources", {})
    # Nothing else would be collected, and pytest exits 5 for that.
    assert (target / "tests" / "test_smoke.py").is_file()


def test_sample_is_the_default(new_app) -> None:
    target = new_app()[0]
    assert (target / "modules" / "hello").is_dir()
    assert "simple_module_hello" in (target / "host" / "pyproject.toml").read_text()


def test_no_sample_is_harmless_with_flat(new_app) -> None:
    target = new_app("--flat", "--no-sample")[0]
    assert not (target / "modules").exists()


@pytest.mark.parametrize("flat", [True, False])
def test_tests_follow_the_apps_tenancy(new_app, tmp_path: Path, flat: bool) -> None:
    layout = ["--flat"] if flat else []
    off = new_app(*layout, parent=tmp_path / "off")[0]
    on = new_app(*layout, "--tenancy", parent=tmp_path / "on")[0]

    def ini(root: Path) -> dict:
        return tomllib.loads((root / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]

    assert ini(off)["sm_test_multi_tenant"] is False
    assert ini(off)["asyncio_mode"] == "auto"  # the rest of the table is kept
    assert "sm_test_multi_tenant" not in ini(on)
    if not flat:
        host = tomllib.loads((off / "host" / "pyproject.toml").read_text())
        assert host["tool"]["pytest"]["ini_options"]["sm_test_multi_tenant"] is False


def test_removing_a_module_recipe_matches_the_scaffold(new_app) -> None:
    """docs/guide/project-structure.md "Removing a module" edits exactly these places."""
    target = new_app()[0]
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
