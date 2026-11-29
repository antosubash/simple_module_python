"""Scaffolded areas keep imports and wheel source selection usable."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tomllib
from pathlib import Path

from simple_module_cli.scaffold.scaffolding import create_module


def test_scaffolded_modules_import_independently(tmp_path: Path):
    """Every scaffolded Python file imports on its own for each distinct package tree."""
    variant_packages: dict[str, dict[str, str]] = {}
    for variant in ("workspace", "standalone", "framework_repo"):
        dest = create_module(
            tmp_path / variant,
            name="layout_import_probe",
            standalone=variant == "standalone",
            framework_repo=variant == "framework_repo",
        )
        package = dest / "layout_import_probe"
        assert {p.name for p in package.iterdir()} == {
            "__init__.py",
            "py.typed",
            "module.py",
            "models.py",
            "contracts",
            "core",
            "web",
            "pages",
            "locales",
        }
        for area in ("core", "web", "web/endpoints"):
            tree = ast.parse((package / area / "__init__.py").read_text())
            assert len(tree.body) == 1 and ast.get_docstring(tree)

        variant_packages[variant] = {
            p.relative_to(package).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(package.rglob("*.py"))
        }

        wheel = tomllib.loads((dest / "pyproject.toml").read_text())["tool"]["hatch"]["build"][
            "targets"
        ]["wheel"]
        assert wheel["packages"] == ["layout_import_probe"]
        assert set(wheel["exclude"]) == {
            "**/*.test.*",
            "**/*.spec.*",
            "**/test-dom.tsx",
            "**/page-tests/**",
        }
        assert not (dest / "tsconfig.json").exists()

    # Deduplicate only when the entire generated Python package snapshot is
    # byte-identical (e.g. standalone == workspace), so a variant with any
    # differing sibling module still runs every file's isolated import check.
    checked_trees: set[tuple[tuple[str, str], ...]] = set()
    for variant in ("workspace", "standalone", "framework_repo"):
        snapshot = tuple(sorted(variant_packages[variant].items()))
        if snapshot in checked_trees:
            continue
        checked_trees.add(snapshot)
        dest = tmp_path / variant
        for rel_py in variant_packages[variant]:
            name = ".".join((Path("layout_import_probe") / rel_py).with_suffix("").parts)
            if name.endswith(".__init__"):
                name = name.removesuffix(".__init__")
            result = subprocess.run(
                [sys.executable, "-c", f"import {name}"],
                env={**os.environ, "PYTHONPATH": str(dest)},
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert result.returncode == 0, f"{variant}/{name}: {result.stderr}"
