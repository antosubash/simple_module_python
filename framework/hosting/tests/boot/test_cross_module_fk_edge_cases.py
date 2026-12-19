"""Multi-app rebinding, late-parent shadow, and namespace edge-case FK tests (#1466)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from _fk_test_helpers import cleanup_bases, create_parent_child_tables
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db import init_db
from simple_module_db.models.base import create_module_base
from simple_module_db.schema._metadata import prepare_module_models
from simple_module_hosting.boot import _lifespan, app_builder
from simple_module_test import build_test_app
from sqlalchemy.exc import NoReferencedColumnError
from sqlmodel import Field


def test_sequential_apps_rebind_cross_module_fk_to_active_parent() -> None:
    """A binding made during app 1 rebinds cleanly when app 2 enables a different parent."""
    pa_name, pb_name, pc_name, child_name = (
        "p3_rebind_pa",
        "p3_rebind_pb",
        "p3_rebind_pc",
        "p3_rebind_child",
    )
    pa_base = create_module_base(pa_name)
    pb_base = create_module_base(pb_name)
    pc_base = create_module_base(pc_name)
    child_base = create_module_base(child_name)

    class _ParentA(ModuleBase):
        meta = ModuleMeta(name="P3RebindPa", route_prefix="/api/p3a", view_prefix="/p3a")

    class _ParentB(ModuleBase):
        meta = ModuleMeta(name="P3RebindPb", route_prefix="/api/p3b", view_prefix="/p3b")

    class _ParentC(ModuleBase):
        meta = ModuleMeta(name="P3RebindPc", route_prefix="/api/p3c", view_prefix="/p3c")

    class _Child(ModuleBase):
        meta = ModuleMeta(name="P3RebindChild", route_prefix="/api/p3ch", view_prefix="/p3ch")

    try:

        class ParentATbl(pa_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_shared_parent"
            id: int | None = Field(default=None, primary_key=True)

        class ParentBTbl(pb_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_shared_parent"
            id: int | None = Field(default=None, primary_key=True)

        class ParentCTbl(pc_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_shared_parent"
            other_id: int | None = Field(default=None, primary_key=True)

        class ChildTbl(child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_rebind_child_tbl"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="p3_shared_parent.id")

        fk = next(iter(child_base.metadata.tables["p3_rebind_child_tbl"].foreign_keys))
        # App 1 enables only Parent A (child disabled -> binds to Parent A).
        build_test_app(_ParentA)
        assert fk.column is pa_base.metadata.tables["p3_shared_parent"].c.id

        # App 2 enables Parent B + child -> rebinds to Parent B.
        build_test_app(_ParentB, _Child)
        assert fk.column is pb_base.metadata.tables["p3_shared_parent"].c.id

        # App 3 enables Parent C (missing 'id') + child -> raises loudly.
        with pytest.raises(NoReferencedColumnError):
            build_test_app(_ParentC, _Child)
    finally:
        cleanup_bases(
            (pa_name, pa_base),
            (pb_name, pb_base),
            (pc_name, pc_base),
            (child_name, child_base),
        )


async def test_disabled_shadow_does_not_block_late_registered_enabled_parent(
    settings, monkeypatch
) -> None:
    """A disabled shadow table missing a column cannot fail create_app before startup registers."""
    shadow_name, child_name, late_name = "p3_late_shadow", "p3_late_child", "p3_late_real"
    shadow_base = create_module_base(shadow_name)
    child_base = create_module_base(child_name)
    late_base = create_module_base(late_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    models: dict[str, type] = {}

    class _LateParentMod(ModuleBase):
        meta = ModuleMeta(name="P3LateReal", route_prefix="/api/p3lr", view_prefix="/p3lr")

        async def on_startup(self, app) -> None:
            class RealParent(late_base, table=True):  # ty: ignore[unsupported-base]
                __tablename__ = "p3_late_target"
                id: int | None = Field(default=None, primary_key=True)
                name: str

            models["parent"] = RealParent

    class _ChildMod(ModuleBase):
        meta = ModuleMeta(
            name="P3LateChild",
            route_prefix="/api/p3lc",
            view_prefix="/p3lc",
            depends_on=("P3LateReal",),
        )

    try:

        class ShadowParent(shadow_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_late_target"
            wrong_col: int | None = Field(default=None, primary_key=True)

        class LateChild(child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_late_child_tbl"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="p3_late_target.id")

        await create_parent_child_tables(db_state.engine, "p3_late_target", "p3_late_child_tbl")
        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_LateParentMod(), _ChildMod()]
        )
        monkeypatch.setattr(
            _lifespan, "migration_status", AsyncMock(return_value={"is_current": True})
        )
        monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())

        app = app_builder.create_app(
            settings.model_copy(update={"multi_tenant": False}), database=db_state
        )
        async with app.router.lifespan_context(app):
            fk = next(iter(child_base.metadata.tables["p3_late_child_tbl"].foreign_keys))
            assert fk.column is late_base.metadata.tables["p3_late_target"].c.id
            async with app.state.sm.db.session_factory() as session:
                parent = models["parent"](name="real")
                session.add(parent)
                await session.flush()
                child = LateChild(parent_id=parent.id)
                session.add(child)
                await session.flush()
                await session.commit()
                assert child.id is not None
    finally:
        await db_state.engine.dispose()
        cleanup_bases(
            (shadow_name, shadow_base),
            (child_name, child_base),
            (late_name, late_base),
        )


async def test_tableless_namespaced_module_and_empty_exact_base_fallthrough(
    settings, monkeypatch, tmp_path
) -> None:
    """Tableless dotted pkg claims neither meta nor flat disabled base; empty exact falls back."""
    import importlib

    from _fk_test_helpers import cleanup_packages

    disabled_meta_name = "p3_billing"
    disabled_flat_name = "p3_vendor_billing"
    exact_empty_name = "p3_acme.ledger"
    flat_pop_name = "p3_acme_ledger"
    disabled_meta_base = create_module_base(disabled_meta_name)
    disabled_flat_base = create_module_base(disabled_flat_name)
    exact_empty_base = create_module_base(exact_empty_name)
    flat_pop_base = create_module_base(flat_pop_name)
    flat_pop_base._sm_owner_modules.add("p3_acme.ledger.models")
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    pkg_dir = tmp_path / "p3_vendor" / "billing"
    pkg_dir.mkdir(parents=True)
    (tmp_path / "p3_vendor" / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "module.py").write_text(
        "from simple_module_core import ModuleBase, ModuleMeta\n"
        "class VendorBilling(ModuleBase):\n"
        "    meta = ModuleMeta(name='P3Billing', route_prefix='/api/p3vb', view_prefix='/p3vb')\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()

    class _AcmeLedger(ModuleBase):
        meta = ModuleMeta(name="P3Ledger", route_prefix="/api/p3al", view_prefix="/p3al")

    _AcmeLedger.__module__ = "p3_acme.ledger.module"

    try:
        vendor_cls = importlib.import_module("p3_vendor.billing.module").VendorBilling

        class DisabledMetaParent(disabled_meta_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_dis_parent"
            id: int | None = Field(default=None, primary_key=True)

        class DisabledMetaBroken(disabled_meta_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_dis_broken"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="p3_dis_parent.missing_col")

        class DisabledFlatParent(disabled_flat_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_dis_flat_parent"
            id: int | None = Field(default=None, primary_key=True)

        class DisabledFlatBroken(disabled_flat_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_dis_flat_broken"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="p3_dis_flat_parent.missing_col")

        class LedgerParent(flat_pop_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_ledger_parent"
            id: int | None = Field(default=None, primary_key=True)

        class LedgerBroken(flat_pop_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p3_ledger_broken"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="p3_ledger_parent.missing_col")

        # Tableless dotted p3_vendor.billing must not claim disabled 'p3_billing'
        # or disabled flattened 'p3_vendor_billing'.
        boot_settings = settings.model_copy(update={"multi_tenant": False})
        monkeypatch.setattr(app_builder, "discover_modules", lambda **kwargs: [vendor_cls()])
        app_builder.create_app(boot_settings, database=db_state)
        build_test_app(vendor_cls)

        # Empty exact base 'p3_acme.ledger' must fall through to owned 'p3_acme_ledger'.
        with pytest.raises(NoReferencedColumnError):
            prepare_module_models([_AcmeLedger()])
    finally:
        await db_state.engine.dispose()
        cleanup_bases(
            (disabled_meta_name, disabled_meta_base),
            (disabled_flat_name, disabled_flat_base),
            (exact_empty_name, exact_empty_base),
            (flat_pop_name, flat_pop_base),
        )
        cleanup_packages("p3_vendor")
