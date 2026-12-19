"""Regression tests for create_app model import and cross-module FK resolution (#1466)."""

from __future__ import annotations

import importlib
import sys

import pytest
from _fk_test_helpers import (
    cleanup_bases,
    cleanup_packages,
    create_parent_child_tables,
    write_module_pkg,
)
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db import init_db
from simple_module_db.models import base as base_mod
from simple_module_db.models.base import create_module_base
from simple_module_db.schema._metadata import resolve_cross_module_foreign_keys
from simple_module_hosting.boot import app_builder
from sqlalchemy.exc import NoReferencedColumnError
from sqlmodel import Field, select


async def test_create_app_imports_conventional_models_and_resolves_fks(
    settings, monkeypatch, tmp_path
) -> None:
    """create_app imports enabled <pkg>.models (not disabled ones) and binds cross-module FKs."""
    parent_pkg, child_pkg, disabled_pkg = (
        "new01_boot_parent_pkg",
        "new01_boot_child_pkg",
        "new01_boot_disabled_pkg",
    )
    write_module_pkg(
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
    write_module_pkg(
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
    write_module_pkg(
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

        await create_parent_child_tables(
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
                cleanup_bases((pkg, base))
        cleanup_packages(parent_pkg, child_pkg, disabled_pkg)


async def test_disabled_module_invalid_fks_and_name_collisions(
    settings, monkeypatch, tmp_path
) -> None:
    """Disabled broken FKs (cross-module, local, and alias collisions) do not break create_app."""
    ns_pkg = "new01_vendor.billing"
    disabled_name = "billing"
    write_module_pkg(
        tmp_path,
        ns_pkg,
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class VendorBillingMod(ModuleBase):\n"
        "    meta = ModuleMeta(name='Billing', route_prefix='/api/n1vb', view_prefix='/n1vb')\n",
        "from simple_module_db.models.base import create_module_base\n"
        "from sqlmodel import Field\n"
        f"Base = create_module_base({ns_pkg!r})\n"
        "class VendorInvoice(Base, table=True):\n"
        "    __tablename__ = 'new01_vb_invoice'\n"
        "    id: int | None = Field(default=None, primary_key=True)\n",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    disabled_base = create_module_base(disabled_name)
    local_bad_base = create_module_base("new01_local_bad")
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    class _DisabledBillingMod(ModuleBase):
        meta = ModuleMeta(name="LegacyBilling", route_prefix="/api/n1db", view_prefix="/n1db")

    _DisabledBillingMod.__module__ = "billing.module"

    class _LocalBadMod(ModuleBase):
        meta = ModuleMeta(name="New01LocalBad", route_prefix="/api/n1lb", view_prefix="/n1lb")

    try:
        vendor_cls = importlib.import_module(f"{ns_pkg}.module").VendorBillingMod

        class DisabledBroken(disabled_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_disabled_billing_broken"
            id: int | None = Field(default=None, primary_key=True)
            inv_id: int = Field(foreign_key="new01_vb_invoice.missing_col")

        class LocalParent(local_bad_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_local_parent"
            id: int | None = Field(default=None, primary_key=True)

        class LocalBroken(local_bad_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_local_broken"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="new01_local_parent.missing_col")

        boot_settings = settings.model_copy(update={"multi_tenant": False})
        # Enabled vendor.billing (meta='Billing') must not mark disabled 'billing' base strict,
        # and disabled malformed local FKs must be tolerated.
        monkeypatch.setattr(app_builder, "discover_modules", lambda **kwargs: [vendor_cls()])
        app_builder.create_app(boot_settings, database=db_state)

        # Enabling either broken module or explicit bases must expose NoReferencedColumnError.
        monkeypatch.setattr(app_builder, "discover_modules", lambda **kwargs: [_LocalBadMod()])
        with pytest.raises(NoReferencedColumnError):
            app_builder.create_app(boot_settings, database=db_state)

        with pytest.raises(NoReferencedColumnError):
            resolve_cross_module_foreign_keys((local_bad_base,))

        monkeypatch.setattr(
            app_builder,
            "discover_modules",
            lambda **kwargs: [vendor_cls(), _DisabledBillingMod()],
        )
        with pytest.raises(NoReferencedColumnError):
            app_builder.create_app(boot_settings, database=db_state)
    finally:
        await db_state.engine.dispose()
        vendor_base = base_mod._base_cache.get(ns_pkg)
        if vendor_base is not None:
            cleanup_bases((ns_pkg, vendor_base))
        cleanup_bases((disabled_name, disabled_base), ("new01_local_bad", local_bad_base))
        cleanup_packages("new01_vendor")


async def test_participating_target_table_takes_precedence_over_disabled_shadow(
    settings, monkeypatch
) -> None:
    """A disabled base registered later with a duplicate table cannot shadow enabled targets."""
    en_parent_name, en_child_name, dis_shadow_name = (
        "new01_prec_parent",
        "new01_prec_child",
        "new01_prec_shadow",
    )
    en_parent_base = create_module_base(en_parent_name)
    en_child_base = create_module_base(en_child_name)
    dis_shadow_base = create_module_base(dis_shadow_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    class _ParentMod(ModuleBase):
        meta = ModuleMeta(name="New01PrecParent", route_prefix="/api/n1pp", view_prefix="/n1pp")

    class _ChildMod(ModuleBase):
        meta = ModuleMeta(
            name="New01PrecChild",
            route_prefix="/api/n1pc",
            view_prefix="/n1pc",
            depends_on=("New01PrecParent",),
        )

    try:

        class RealParent(en_parent_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_shared_target"
            id: int | None = Field(default=None, primary_key=True)

        class RealChild(en_child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_prec_child_item"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="new01_shared_target.id")

        # Registered later in all_module_bases with the same table name and missing 'id'.
        class ShadowParent(dis_shadow_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_shared_target"
            other_id: int | None = Field(default=None, primary_key=True)

        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_ParentMod(), _ChildMod()]
        )
        app_builder.create_app(
            settings.model_copy(update={"multi_tenant": False}), database=db_state
        )

        fk = next(iter(en_child_base.metadata.tables["new01_prec_child_item"].foreign_keys))
        assert fk.column is en_parent_base.metadata.tables["new01_shared_target"].c.id
    finally:
        await db_state.engine.dispose()
        cleanup_bases(
            (en_parent_name, en_parent_base),
            (en_child_name, en_child_base),
            (dis_shadow_name, dis_shadow_base),
        )
