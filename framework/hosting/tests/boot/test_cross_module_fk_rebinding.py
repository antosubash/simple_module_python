"""Regression tests for multi-app FK rebinding safety, cache invalidation, and types (#1466)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _fk_test_helpers import cleanup_bases, create_parent_child_tables
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db import init_db
from simple_module_db.models.base import create_module_base
from simple_module_db.schema._metadata import (
    resolve_cross_module_foreign_keys,
    resolve_foreign_keys_if_changed,
)
from simple_module_hosting.boot import _lifespan, app_builder
from sqlalchemy import Column, ForeignKey, Integer, String, Table
from sqlalchemy.exc import NoReferencedColumnError
from sqlmodel import Field


async def test_failed_rebind_preserves_prior_binding_and_revisiting_app_a_rebinds(
    settings, monkeypatch
) -> None:
    """Failed rebind keeps prior binding intact; A -> B -> A invalidates app A's snapshot."""
    pa_name, pb_name, pc_name, child_name = (
        "p4_rb_pa",
        "p4_rb_pb",
        "p4_rb_pc",
        "p4_rb_child",
    )
    pa_base = create_module_base(pa_name)
    pb_base = create_module_base(pb_name)
    pc_base = create_module_base(pc_name)
    child_base = create_module_base(child_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    class _ParentA(ModuleBase):
        meta = ModuleMeta(name="P4RbPa", route_prefix="/api/p4a", view_prefix="/p4a")

    class _ParentB(ModuleBase):
        meta = ModuleMeta(name="P4RbPb", route_prefix="/api/p4b", view_prefix="/p4b")

    class _ParentC(ModuleBase):
        meta = ModuleMeta(name="P4RbPc", route_prefix="/api/p4c", view_prefix="/p4c")

    class _Child(ModuleBase):
        meta = ModuleMeta(name="P4RbChild", route_prefix="/api/p4ch", view_prefix="/p4ch")

    try:

        class ParentA(pa_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p4_shared_parent"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        class ParentB(pb_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p4_shared_parent"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        class ParentC(pc_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p4_shared_parent"
            wrong_id: int | None = Field(default=None, primary_key=True)

        class Child(child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "p4_rb_child_tbl"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="p4_shared_parent.id")

        fk = next(iter(child_base.metadata.tables["p4_rb_child_tbl"].foreign_keys))
        await create_parent_child_tables(db_state.engine, "p4_shared_parent", "p4_rb_child_tbl")
        monkeypatch.setattr(
            _lifespan, "migration_status", AsyncMock(return_value={"is_current": True})
        )
        monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())
        boot_settings = settings.model_copy(update={"multi_tenant": False})

        # 1. Initialize App A (ParentA + Child).
        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_ParentA(), _Child()]
        )
        app_a = app_builder.create_app(boot_settings, database=db_state)
        assert fk.column is pa_base.metadata.tables["p4_shared_parent"].c.id

        # 2. Failed strict rebind (ParentC + Child) must NOT destroy App A's valid binding.
        with pytest.raises(NoReferencedColumnError):
            resolve_cross_module_foreign_keys(modules=[_ParentC(), _Child()])
        assert fk.column is pa_base.metadata.tables["p4_shared_parent"].c.id

        # 3. Non-participating skip (ParentC only, Child disabled) must NOT destroy binding.
        resolve_cross_module_foreign_keys(modules=[_ParentC()])
        assert fk.column is pa_base.metadata.tables["p4_shared_parent"].c.id

        # 4. App B (ParentB + Child) rebinds to ParentB.
        state_b = SimpleNamespace()
        assert resolve_foreign_keys_if_changed(state_b, modules=[_ParentB(), _Child()]) is True
        assert fk.column is pb_base.metadata.tables["p4_shared_parent"].c.id
        assert resolve_foreign_keys_if_changed(state_b, modules=[_ParentB(), _Child()]) is False

        # 5. Entering App A's lifespan detects generation bump and rebinds back to ParentA.
        async with app_a.router.lifespan_context(app_a):
            assert fk.column is pa_base.metadata.tables["p4_shared_parent"].c.id
            async with app_a.state.sm.db.session_factory() as session:
                parent = ParentA(name="alpha")
                session.add(parent)
                await session.flush()
                child = Child(parent_id=parent.id)
                session.add(child)
                await session.flush()
                await session.commit()
                assert child.id is not None
    finally:
        await db_state.engine.dispose()
        cleanup_bases(
            (pa_name, pa_base),
            (pb_name, pb_base),
            (pc_name, pc_base),
            (child_name, child_base),
        )


def test_rebind_updates_inferred_column_type_and_preserves_explicit_type() -> None:
    """Inferred child FK column types update across rebinds; explicit types stay fixed."""
    p_int_name, p_str_name, child_name = "p4_tint", "p4_tstr", "p4_tchild"
    p_int_base = create_module_base(p_int_name)
    p_str_base = create_module_base(p_str_name)
    child_base = create_module_base(child_name)

    class _IntMod(ModuleBase):
        meta = ModuleMeta(name="P4Tint", route_prefix="/api/p4ti", view_prefix="/p4ti")

    class _StrMod(ModuleBase):
        meta = ModuleMeta(name="P4Tstr", route_prefix="/api/p4ts", view_prefix="/p4ts")

    class _ChildMod(ModuleBase):
        meta = ModuleMeta(name="P4Tchild", route_prefix="/api/p4tc", view_prefix="/p4tc")

    try:
        p_int = Table(
            "p4_typed_parent", p_int_base.metadata, Column("id", Integer, primary_key=True)
        )
        p_str = Table(
            "p4_typed_parent", p_str_base.metadata, Column("id", String(32), primary_key=True)
        )
        child_tbl = Table(
            "p4_typed_child",
            child_base.metadata,
            Column("id", Integer, primary_key=True),
            Column("inferred_pid", ForeignKey("p4_typed_parent.id")),
            Column("explicit_pid", Integer, ForeignKey("p4_typed_parent.id")),
        )

        resolve_cross_module_foreign_keys(modules=[_IntMod(), _ChildMod()])
        assert isinstance(child_tbl.c.inferred_pid.type, Integer)
        assert isinstance(child_tbl.c.explicit_pid.type, Integer)
        for fk in child_tbl.foreign_keys:
            assert fk.column is p_int.c.id

        resolve_cross_module_foreign_keys(modules=[_StrMod(), _ChildMod()])
        assert isinstance(child_tbl.c.inferred_pid.type, String)
        assert isinstance(child_tbl.c.explicit_pid.type, Integer)
        for fk in child_tbl.foreign_keys:
            assert fk.column is p_str.c.id
    finally:
        cleanup_bases(
            (p_int_name, p_int_base),
            (p_str_name, p_str_base),
            (child_name, child_base),
        )
