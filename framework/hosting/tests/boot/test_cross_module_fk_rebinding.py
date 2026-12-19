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


def test_shorthand_and_link_to_name_foreign_keys_bind_and_rebind() -> None:
    """Table-only ForeignKey('parent') and link_to_name=True validate, bind, and rebind."""
    pa_name, pb_name, child_name = "p4_sh_pa", "p4_sh_pb", "p4_sh_child"
    pa_base = create_module_base(pa_name)
    pb_base = create_module_base(pb_name)
    child_base = create_module_base(child_name)

    class _PaMod(ModuleBase):
        meta = ModuleMeta(name="P4ShPa", route_prefix="/api/p4sha", view_prefix="/p4sha")

    class _PbMod(ModuleBase):
        meta = ModuleMeta(name="P4ShPb", route_prefix="/api/p4shb", view_prefix="/p4shb")

    class _ChildMod(ModuleBase):
        meta = ModuleMeta(name="P4ShChild", route_prefix="/api/p4shc", view_prefix="/p4shc")

    try:
        pa = Table(
            "p4_sh_parent",
            pa_base.metadata,
            Column("id", Integer, primary_key=True),
            Column("db_code", String(16), key="code_alias", unique=True),
        )
        pb = Table(
            "p4_sh_parent",
            pb_base.metadata,
            Column("id", Integer, primary_key=True),
            Column("db_code", String(32), key="code_alias", unique=True),
        )
        from sqlalchemy import ForeignKeyConstraint

        child = Table(
            "p4_sh_child_tbl",
            child_base.metadata,
            Column("id", ForeignKey("p4_sh_parent", name="fk_p4_sh_parent"), primary_key=True),
            Column("ref_code", ForeignKey("p4_sh_parent.db_code", link_to_name=True)),
            Column("const_code", String(32)),
            ForeignKeyConstraint(["const_code"], ["p4_sh_parent.db_code"], link_to_name=True),
        )
        fk_short = next(iter(child.c.id.foreign_keys))
        fk_named = next(iter(child.c.ref_code.foreign_keys))
        fk_const = next(iter(child.c.const_code.foreign_keys))

        resolve_cross_module_foreign_keys(modules=[_PaMod(), _ChildMod()])
        assert fk_short.column is pa.c.id
        assert fk_named.column is pa.c.code_alias
        assert fk_const.column is pa.c.code_alias
        assert isinstance(child.c.id.type, Integer)
        assert isinstance(child.c.ref_code.type, String)

        resolve_cross_module_foreign_keys(modules=[_PbMod(), _ChildMod()])
        assert fk_short.column is pb.c.id
        assert fk_named.column is pb.c.code_alias
        assert fk_const.column is pb.c.code_alias
        assert child.c.ref_code.type.length == 32

        # Merging metadata for Alembic after runtime resolution preserves link_to_name colspecs.
        from alembic.autogenerate import compare_metadata
        from alembic.runtime.migration import MigrationContext
        from simple_module_db.schema._metadata import merge_module_metadata
        from sqlalchemy import create_engine

        merged = merge_module_metadata((pb_base, child_base))
        for col_name in ("ref_code", "const_code"):
            merged_fk = next(iter(merged.tables["p4_sh_child_tbl"].c[col_name].foreign_keys))
            assert merged_fk.column is merged.tables["p4_sh_parent"].c.code_alias
        with create_engine("sqlite://").begin() as conn:
            merged.create_all(conn)
            mctx = MigrationContext.configure(conn, opts={"target_metadata": merged})
            assert compare_metadata(mctx, merged) == []
    finally:
        cleanup_bases((pa_name, pa_base), (pb_name, pb_base), (child_name, child_base))


def test_multi_hop_inferred_fk_types_propagate_in_reverse_base_order() -> None:
    """Inferred FK types propagate across cross- and same-module chains regardless of order."""
    from simple_module_test.db._schema import _sync_create_all_with_metadata_events
    from sqlalchemy import create_engine

    p_name, m_name, c_name = "p4_hop_p", "p4_hop_m", "p4_hop_c"
    p_base, m_base, c_base = (
        create_module_base(p_name),
        create_module_base(m_name),
        create_module_base(c_name),
    )
    try:
        p = Table("p4_hop_parent", p_base.metadata, Column("id", Integer, primary_key=True))
        m = Table(
            "p4_hop_mid",
            m_base.metadata,
            Column("id", ForeignKey("p4_hop_parent.id"), primary_key=True),
        )
        c = Table(
            "p4_hop_child",
            c_base.metadata,
            Column("id", ForeignKey("p4_hop_mid.id"), primary_key=True),
        )
        d = Table(
            "p4_hop_detail",
            c_base.metadata,
            Column("id", Integer, primary_key=True),
            Column("child_id", ForeignKey("p4_hop_child.id")),
        )
        resolve_cross_module_foreign_keys((c_base, m_base, p_base))
        assert isinstance(m.c.id.type, Integer)
        assert isinstance(c.c.id.type, Integer)
        assert isinstance(d.c.child_id.type, Integer)
        with create_engine("sqlite://").begin() as conn:
            _sync_create_all_with_metadata_events(conn, [c_base, m_base, p_base], [d, c, m, p])
    finally:
        cleanup_bases((p_name, p_base), (m_name, m_base), (c_name, c_base))
