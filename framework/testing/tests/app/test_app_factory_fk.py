"""Cross-module model import and FK resolution tests for build_test_app (#1466)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db.models import base as base_mod
from simple_module_db.models.base import create_module_base
from simple_module_test import build_test_app
from sqlalchemy import text
from sqlalchemy.exc import NoReferencedColumnError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import Field
from sqlmodel.ext.asyncio.session import AsyncSession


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


async def test_build_test_app_imports_conventional_models_and_resolves_fks(
    monkeypatch, tmp_path
) -> None:
    """build_test_app imports passed <pkg>.models (skipping disabled) and binds cross-module FKs."""
    parent_pkg, child_pkg, disabled_pkg = (
        "dx10_conv_parent_pkg",
        "dx10_conv_child_pkg",
        "dx10_conv_disabled_pkg",
    )
    _write_pkg(
        tmp_path,
        parent_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class ParentMod(ModuleBase):\n"
        "    meta = ModuleMeta(\n"
        "        name='Dx10ConvParent', route_prefix='/api/d10p', view_prefix='/d10p'\n"
        "    )\n",
        "from simple_module_db.models.base import create_module_base\n"
        "from sqlmodel import Field\n"
        f"Base = create_module_base({parent_pkg!r})\n"
        "class ParentItem(Base, table=True):\n"
        "    __tablename__ = 'dx10_conv_parent_item'\n"
        "    id: int | None = Field(default=None, primary_key=True)\n"
        "    name: str\n",
    )
    _write_pkg(
        tmp_path,
        child_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class ChildMod(ModuleBase):\n"
        "    meta = ModuleMeta(\n"
        "        name='Dx10ConvChild', route_prefix='/api/d10c', view_prefix='/d10c',\n"
        "        depends_on=('Dx10ConvParent',),\n"
        "    )\n",
        "from simple_module_db.models.base import create_module_base\n"
        "from sqlmodel import Field\n"
        f"Base = create_module_base({child_pkg!r})\n"
        "class ChildItem(Base, table=True):\n"
        "    __tablename__ = 'dx10_conv_child_item'\n"
        "    id: int | None = Field(default=None, primary_key=True)\n"
        "    parent_id: int = Field(foreign_key='dx10_conv_parent_item.id')\n",
    )
    _write_pkg(
        tmp_path,
        disabled_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class DisabledMod(ModuleBase):\n"
        "    meta = ModuleMeta(\n"
        "        name='Dx10Disabled', route_prefix='/api/d10d', view_prefix='/d10d'\n"
        "    )\n",
        "raise AssertionError('disabled module models must not be imported')\n",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        parent_cls = importlib.import_module(f"{parent_pkg}.module").ParentMod
        child_cls = importlib.import_module(f"{child_pkg}.module").ChildMod
        assert f"{parent_pkg}.models" not in sys.modules
        assert f"{child_pkg}.models" not in sys.modules
        assert f"{disabled_pkg}.models" not in sys.modules

        build_test_app(parent_cls, child_cls)

        assert f"{parent_pkg}.models" in sys.modules
        assert f"{child_pkg}.models" in sys.modules
        assert f"{disabled_pkg}.models" not in sys.modules
        parent_models = sys.modules[f"{parent_pkg}.models"]
        child_models = sys.modules[f"{child_pkg}.models"]

        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE dx10_conv_parent_item "
                    "(id INTEGER PRIMARY KEY, name VARCHAR NOT NULL)"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE dx10_conv_child_item "
                    "(id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER NOT NULL REFERENCES dx10_conv_parent_item(id))"
                )
            )

        session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with session_factory() as session:
            parent = parent_models.ParentItem(name="beta")
            session.add(parent)
            await session.flush()
            child = child_models.ChildItem(parent_id=parent.id)
            session.add(child)
            await session.flush()
            await session.commit()
            assert child.id is not None
    finally:
        await engine.dispose()
        for pkg in (parent_pkg, child_pkg, disabled_pkg):
            base = base_mod._base_cache.get(pkg)
            if base is not None:
                _cleanup_bases((pkg, base))
        _cleanup_packages(parent_pkg, child_pkg, disabled_pkg)


def test_build_test_app_ignores_disabled_invalid_fk_and_exposes_enabled_error() -> None:
    """An unrelated disabled base with a broken FK does not break build_test_app."""
    p_name, bad_name = "dx10_iso_parent", "dx10_iso_broken"
    p_base, bad_base = create_module_base(p_name), create_module_base(bad_name)

    class _GoodMod(ModuleBase):
        meta = ModuleMeta(name="Dx10IsoParent", route_prefix="/api/d10g", view_prefix="/d10g")

    class _BrokenMod(ModuleBase):
        meta = ModuleMeta(name="Dx10IsoBroken", route_prefix="/api/d10b", view_prefix="/d10b")

    try:

        class IsoParent(p_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx10_iso_parent_item"
            id: int | None = Field(default=None, primary_key=True)

        class IsoBroken(bad_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx10_iso_broken_item"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="dx10_iso_parent_item.missing_col")

        build_test_app(_GoodMod)

        with pytest.raises(NoReferencedColumnError):
            build_test_app(_GoodMod, _BrokenMod)
    finally:
        _cleanup_bases((p_name, p_base), (bad_name, bad_base))


def test_build_test_app_prefers_enabled_target_over_disabled_shadow() -> None:
    """A disabled base registered later with the same table name cannot shadow enabled targets."""
    en_parent_name, en_child_name, dis_shadow_name = (
        "dx10_prec_parent",
        "dx10_prec_child",
        "dx10_prec_shadow",
    )
    en_parent_base = create_module_base(en_parent_name)
    en_child_base = create_module_base(en_child_name)
    dis_shadow_base = create_module_base(dis_shadow_name)

    class _ParentMod(ModuleBase):
        meta = ModuleMeta(name="Dx10PrecParent", route_prefix="/api/d10pp", view_prefix="/d10pp")

    class _ChildMod(ModuleBase):
        meta = ModuleMeta(
            name="Dx10PrecChild",
            route_prefix="/api/d10pc",
            view_prefix="/d10pc",
            depends_on=("Dx10PrecParent",),
        )

    try:

        class RealParent(en_parent_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx10_shared_target"
            id: int | None = Field(default=None, primary_key=True)

        class RealChild(en_child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx10_prec_child_item"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="dx10_shared_target.id")

        class ShadowParent(dis_shadow_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx10_shared_target"
            other_id: int | None = Field(default=None, primary_key=True)

        build_test_app(_ParentMod, _ChildMod)

        fk = next(iter(en_child_base.metadata.tables["dx10_prec_child_item"].foreign_keys))
        assert fk.column is en_parent_base.metadata.tables["dx10_shared_target"].c.id
    finally:
        _cleanup_bases(
            (en_parent_name, en_parent_base),
            (en_child_name, en_child_base),
            (dis_shadow_name, dis_shadow_base),
        )
