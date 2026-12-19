"""Shared helpers for cross-module FK boot and lifespan regression tests (#1466)."""

from __future__ import annotations

import sys
from pathlib import Path

from simple_module_db.models import base as base_mod
from sqlalchemy import text


def cleanup_bases(*pairs: tuple[str, type]) -> None:
    """Remove temporary SQLModel bases created during a test from the global cache."""
    for name, base in pairs:
        base_mod._base_cache.pop(name, None)
        if base in base_mod.all_module_bases:
            base_mod.all_module_bases.remove(base)


def cleanup_packages(*names: str) -> None:
    """Evict temporary synthetic packages from ``sys.modules``."""
    for prefix in names:
        for key in [k for k in sys.modules if k == prefix or k.startswith(f"{prefix}.")]:
            sys.modules.pop(key, None)


def write_module_pkg(root: Path, pkg: str, module_src: str, models_src: str) -> None:
    """Create a synthetic package on disk with ``module.py`` and ``models.py``."""
    pkg_dir = root.joinpath(*pkg.split("."))
    pkg_dir.mkdir(parents=True, exist_ok=True)
    current = root
    for part in pkg.split("."):
        current = current / part
        init_file = current / "__init__.py"
        if not init_file.exists():
            init_file.write_text("", encoding="utf-8")
    (pkg_dir / "module.py").write_text(module_src, encoding="utf-8")
    (pkg_dir / "models.py").write_text(models_src, encoding="utf-8")


async def create_parent_child_tables(engine, parent_table: str, child_table: str) -> None:
    """Create a minimal parent/child SQLite table pair via raw DDL."""
    async with engine.begin() as conn:
        await conn.execute(
            text(f"CREATE TABLE {parent_table} (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL)")
        )
        await conn.execute(
            text(
                f"CREATE TABLE {child_table} ("
                "id INTEGER PRIMARY KEY, "
                f"parent_id INTEGER NOT NULL REFERENCES {parent_table}(id))"
            )
        )
