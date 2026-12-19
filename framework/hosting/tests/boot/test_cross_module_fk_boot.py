"""Regression tests for create_app model import and cross-module FK resolution (#1466)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db import init_db
from simple_module_db.models import base as base_mod
from simple_module_db.models.base import create_module_base
from simple_module_hosting.boot import app_builder
from sqlalchemy import text
from sqlalchemy.exc import NoReferencedColumnError
from sqlmodel import Field, select


def _cleanup_bases(*pairs: tuple[str, type]) -> None:
    for name, base in pairs:
        base_mod._base_cache.pop(name, None)
        if base in base_mod.all_module_bases:
            base_mod.all_module_bases.remove(base)


def _cleanup_packages(*names: str) -> None:
    for prefix in names:
        for key in [k for k in sys.modules if k == prefix or k.startswith(f"{prefix}.")]:
            sys.modules.pop(key, None)


def _write_pkg(root: Path, pkg: str, module_src: str, models_src: str) -> None:
    pkg_dir = root / pkg
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "module.py").write_text(module_src, encoding="utf-8")
    (pkg_dir / "models.py").write_text(models_src, encoding="utf-8")


async def _create_parent_child_tables(engine, parent_table: str, child_table: str) -> None:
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


async def test_create_app_imports_conventional_models_and_resolves_fks(
    settings, monkeypatch, tmp_path
) -> None:
    """create_app imports enabled <pkg>.models (not disabled ones) and binds cross-module FKs."""
    parent_pkg, child_pkg, disabled_pkg = (
        "new01_boot_parent_pkg",
        "new01_boot_child_pkg",
        "new01_boot_disabled_pkg",
    )
    _write_pkg(
        tmp_path,
        parent_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class ParentMod(ModuleBase):\n"
        "    meta = ModuleMeta(\n"
        "        name='New01BootParent', route_prefix='/api/n1p', view_prefix='/n1p'\n"
        "    )\n",
        "from simple_module_db.models.base import create_module_base\n"
        "from sqlmodel import Field\n"
        f"Base = create_module_base({parent_pkg!r})\n"
        "class ParentItem(Base, table=True):\n"
        "    __tablename__ = 'new01_conv_parent_item'\n"
        "    id: int | None = Field(default=None, primary_key=True)\n"
        "    name: str\n",
    )
    _write_pkg(
        tmp_path,
        child_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class ChildMod(ModuleBase):\n"
        "    meta = ModuleMeta(\n"
        "        name='New01BootChild', route_prefix='/api/n1c', view_prefix='/n1c',\n"
        "        depends_on=('New01BootParent',),\n"
        "    )\n",
        "from simple_module_db.models.base import create_module_base\n"
        "from sqlmodel import Field\n"
        f"Base = create_module_base({child_pkg!r})\n"
        "class ChildItem(Base, table=True):\n"
        "    __tablename__ = 'new01_conv_child_item'\n"
        "    id: int | None = Field(default=None, primary_key=True)\n"
        "    parent_id: int = Field(foreign_key='new01_conv_parent_item.id')\n",
    )
    _write_pkg(
        tmp_path,
        disabled_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class DisabledMod(ModuleBase):\n"
        "    meta = ModuleMeta(\n"
        "        name='New01Disabled', route_prefix='/api/n1d', view_prefix='/n1d'\n"
        "    )\n",
        "raise AssertionError('disabled module models must not be imported')\n",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    try:
        parent_cls = importlib.import_module(f"{parent_pkg}.module").ParentMod
        child_cls = importlib.import_module(f"{child_pkg}.module").ChildMod
        assert f"{parent_pkg}.models" not in sys.modules
        assert f"{child_pkg}.models" not in sys.modules
        assert f"{disabled_pkg}.models" not in sys.modules

        await _create_parent_child_tables(
            db_state.engine, "new01_conv_parent_item", "new01_conv_child_item"
        )
        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [parent_cls(), child_cls()]
        )
        app = app_builder.create_app(
            settings.model_copy(update={"multi_tenant": False}), database=db_state
        )

        assert f"{parent_pkg}.models" in sys.modules
        assert f"{child_pkg}.models" in sys.modules
        assert f"{disabled_pkg}.models" not in sys.modules
        parent_models = sys.modules[f"{parent_pkg}.models"]
        child_models = sys.modules[f"{child_pkg}.models"]
        assert set(parent_models.Base.metadata.tables) == {"new01_conv_parent_item"}
        assert set(child_models.Base.metadata.tables) == {"new01_conv_child_item"}

        async with app.state.sm.db.session_factory() as session:
            parent = parent_models.ParentItem(name="acme")
            session.add(parent)
            await session.flush()
            child = child_models.ChildItem(parent_id=parent.id)
            session.add(child)
            await session.flush()
            await session.commit()
            loaded = (
                await session.execute(
                    select(child_models.ChildItem).where(
                        child_models.ChildItem.parent_id == parent.id
                    )
                )
            ).scalar_one()
            assert loaded.id == child.id
    finally:
        await db_state.engine.dispose()
        for pkg in (parent_pkg, child_pkg, disabled_pkg):
            base = base_mod._base_cache.get(pkg)
            if base is not None:
                _cleanup_bases((pkg, base))
        _cleanup_packages(parent_pkg, child_pkg, disabled_pkg)


async def test_disabled_module_invalid_fk_does_not_break_create_app(settings, monkeypatch) -> None:
    """An unrelated disabled base with a broken FK does not fail boot; enabling it raises."""
    p_name, bad_name = "new01_iso_parent", "new01_iso_broken"
    p_base, bad_base = create_module_base(p_name), create_module_base(bad_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    class _GoodMod(ModuleBase):
        meta = ModuleMeta(name="New01IsoParent", route_prefix="/api/n1g", view_prefix="/n1g")

    class _BrokenMod(ModuleBase):
        meta = ModuleMeta(name="New01IsoBroken", route_prefix="/api/n1b", view_prefix="/n1b")

    try:

        class IsoParent(p_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_iso_parent_item"
            id: int | None = Field(default=None, primary_key=True)

        class IsoBroken(bad_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_iso_broken_item"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="new01_iso_parent_item.missing_col")

        boot_settings = settings.model_copy(update={"multi_tenant": False})
        monkeypatch.setattr(app_builder, "discover_modules", lambda **kwargs: [_GoodMod()])
        app_builder.create_app(boot_settings, database=db_state)

        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_GoodMod(), _BrokenMod()]
        )
        with pytest.raises(NoReferencedColumnError):
            app_builder.create_app(boot_settings, database=db_state)
    finally:
        await db_state.engine.dispose()
        _cleanup_bases((p_name, p_base), (bad_name, bad_base))
