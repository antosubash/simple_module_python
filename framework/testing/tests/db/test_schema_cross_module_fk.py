"""Regression tests for cross-module FKs and model import errors in _schema (#1466)."""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db.models import base as base_mod
from simple_module_db.models.base import create_module_base
from simple_module_db.schema._metadata import resolve_cross_module_foreign_keys
from simple_module_test.db import _schema, _sqlite_template, database
from sqlalchemy import Column, ForeignKey, Index, Integer, String, Table, func, inspect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import Field, select
from sqlmodel.ext.asyncio.session import AsyncSession

pytestmark = pytest.mark.skipif(
    database.database_is_postgres(), reason="cross-module SQLite schema regression test"
)


@pytest.fixture
def _isolated_sqlite_template(monkeypatch):
    monkeypatch.setattr(_sqlite_template, "_template", None)
    yield
    if _sqlite_template._template is not None:
        _sqlite_template._template[1].close()


@pytest.fixture
async def memory_engine():
    engine = create_async_engine(database.SQLITE_MEMORY)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_create_all_tables_resolves_cross_module_foreign_keys_and_orm_writes(
    _isolated_sqlite_template, memory_engine
) -> None:
    """Cross-module FKs create cleanly, preserve module ownership, and flush via ORM."""
    parent_name = "dx09_parent"
    child_name = "dx09_child"
    parent_base = create_module_base(parent_name)
    child_base = create_module_base(child_name)

    try:

        class Dx09ParentItem(parent_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx09_parent_item"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        class Dx09ChildItem(child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "dx09_child_item"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="dx09_parent_item.id")

        await _schema._create_all_tables(memory_engine)

        assert set(parent_base.metadata.tables) == {"dx09_parent_item"}
        assert set(child_base.metadata.tables) == {"dx09_child_item"}

        async with memory_engine.connect() as conn:
            table_names = await conn.run_sync(lambda sc: set(inspect(sc).get_table_names()))
            fks = await conn.run_sync(lambda sc: inspect(sc).get_foreign_keys("dx09_child_item"))
        assert {"dx09_parent_item", "dx09_child_item"} <= table_names
        assert any(fk["referred_table"] == "dx09_parent_item" for fk in fks)

        session_factory = async_sessionmaker(
            memory_engine, class_=AsyncSession, expire_on_commit=False
        )
        async with session_factory() as session:
            parent = Dx09ParentItem(name="alpha")
            session.add(parent)
            await session.flush()
            assert parent.id is not None

            child = Dx09ChildItem(parent_id=parent.id)
            session.add(child)
            await session.flush()
            await session.commit()

            loaded = (
                await session.exec(
                    select(Dx09ChildItem).where(Dx09ChildItem.parent_id == parent.id)
                )
            ).one()
            assert loaded.id == child.id
    finally:
        for name, base in ((parent_name, parent_base), (child_name, child_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)
        _schema._ensure_models_imported.cache_clear()


def test_resolve_cross_module_foreign_keys_propagates_column_type_and_is_idempotent() -> None:
    """Implicitly typed FK columns inherit the target type and re-runs are no-ops."""
    parent_name = "dx09_type_parent"
    child_name = "dx09_type_child"
    parent_base = create_module_base(parent_name)
    child_base = create_module_base(child_name)
    try:
        Table(
            "dx09_type_parent_item", parent_base.metadata, Column("id", Integer, primary_key=True)
        )
        child_tbl = Table(
            "dx09_type_child_item",
            child_base.metadata,
            Column("id", Integer, primary_key=True),
            Column("pid", ForeignKey("dx09_type_parent_item.id")),
        )
        assert child_tbl.c.pid.type._isnull
        resolve_cross_module_foreign_keys((parent_base, child_base))
        assert isinstance(child_tbl.c.pid.type, Integer)
        resolve_cross_module_foreign_keys((parent_base, child_base))
        assert isinstance(child_tbl.c.pid.type, Integer)
    finally:
        for name, base in ((parent_name, parent_base), (child_name, child_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)


async def test_create_all_tables_preserves_postgres_ddl_if_on_sqlite(
    _isolated_sqlite_template, memory_engine
) -> None:
    """Postgres-only ddl_if expression indexes are skipped during SQLite schema creation."""
    mod_name = "dx09_ddl_if"
    base = create_module_base(mod_name)
    try:
        tbl = Table(
            "dx09_ddl_if_item",
            base.metadata,
            Column("id", Integer, primary_key=True),
            Column("title", String),
        )
        Index("ix_dx09_pg_only", func.to_tsvector(tbl.c.title)).ddl_if(dialect="postgresql")

        await _schema._create_all_tables(memory_engine)
        async with memory_engine.connect() as conn:
            indexes = await conn.run_sync(lambda sc: inspect(sc).get_indexes("dx09_ddl_if_item"))
        assert [idx["name"] for idx in indexes] == []
    finally:
        base_mod._base_cache.pop(mod_name, None)
        if base in base_mod.all_module_bases:
            base_mod.all_module_bases.remove(base)
        _schema._ensure_models_imported.cache_clear()


def test_ensure_models_imported_reraises_inner_module_not_found(monkeypatch) -> None:
    """Missing <pkg>.models is skipped; broken inner imports inside it still raise."""

    class _NoModelsMod(ModuleBase):
        meta = ModuleMeta(name="Dx09NoModels", route_prefix="/api/dx09-no", view_prefix="/dx09-no")

    class _BrokenModelsMod(ModuleBase):
        meta = ModuleMeta(
            name="Dx09BrokenModels", route_prefix="/api/dx09-br", view_prefix="/dx09-br"
        )

    _NoModelsMod.__module__ = "dx09_missing_pkg.module"
    _BrokenModelsMod.__module__ = "dx09_broken_pkg.module"

    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name == "dx09_missing_pkg.models":
            raise ModuleNotFoundError("No module named 'dx09_missing_pkg.models'", name=name)
        if name == "dx09_broken_pkg.models":
            raise ModuleNotFoundError(
                "No module named 'missing_inner_dep'", name="missing_inner_dep"
            )
        if name.startswith("simple_module_db."):
            return real_import(name, package)
        return SimpleNamespace()

    _schema._ensure_models_imported.cache_clear()
    try:
        monkeypatch.setattr(
            _schema, "discover_modules", lambda: [_NoModelsMod(), _BrokenModelsMod()]
        )
        monkeypatch.setattr(_schema.importlib, "import_module", fake_import)
        with pytest.raises(ModuleNotFoundError, match="missing_inner_dep"):
            _schema._ensure_models_imported()
    finally:
        _schema._ensure_models_imported.cache_clear()


def test_sync_create_all_emits_standalone_sequences_and_metadata_ddl_events() -> None:
    """Global table creation preserves base.metadata sequences and before/after_create events."""
    from sqlalchemy import Sequence, create_mock_engine, event

    mod_name = "dx09_seq_events"
    base = create_module_base(mod_name)
    try:
        seq = Sequence("dx09_standalone_seq", metadata=base.metadata)
        tbl = Table(
            "dx09_seq_item",
            base.metadata,
            Column("id", Integer, primary_key=True, server_default=seq.next_value()),
        )
        fired: list[str] = []
        event.listen(base.metadata, "before_create", lambda *_a, **_kw: fired.append("before"))
        event.listen(base.metadata, "after_create", lambda *_a, **_kw: fired.append("after"))

        emitted: list[str] = []
        mock_conn = create_mock_engine(
            "postgresql://",
            lambda sql, *_a, **_kw: emitted.append(str(sql.compile(dialect=mock_conn.dialect))),
        )
        _schema._sync_create_all_with_metadata_events(mock_conn, [base], [tbl])
        assert fired == ["before", "after"]
        assert any("CREATE SEQUENCE dx09_standalone_seq" in stmt for stmt in emitted)
        assert any("CREATE TABLE dx09_seq_item" in stmt for stmt in emitted)
    finally:
        base_mod._base_cache.pop(mod_name, None)
        if base in base_mod.all_module_bases:
            base_mod.all_module_bases.remove(base)


async def test_create_all_tables_skips_redundant_fk_resolution_when_unchanged(
    _isolated_sqlite_template, memory_engine, monkeypatch
) -> None:
    """Repeated _create_all_tables() calls skip FK scans when metadata/bindings are unchanged."""
    from simple_module_db.schema import _metadata

    calls = 0
    real_resolve = _metadata.resolve_cross_module_foreign_keys

    def counting_resolve(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_resolve(*args, **kwargs)

    monkeypatch.setattr(_metadata, "resolve_cross_module_foreign_keys", counting_resolve)
    monkeypatch.setattr(_schema, "_fk_resolution_state", SimpleNamespace())

    await _schema._create_all_tables(memory_engine)
    assert calls == 1
    await _schema._create_all_tables(memory_engine)
    assert calls == 1
