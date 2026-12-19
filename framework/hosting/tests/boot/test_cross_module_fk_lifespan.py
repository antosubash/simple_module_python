"""Regression tests for lifespan and deferred-startup cross-module FK resolution (#1466)."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

from _fk_test_helpers import cleanup_bases, create_parent_child_tables
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db import init_db
from simple_module_db.models.base import create_module_base
from simple_module_db.schema import _metadata
from simple_module_hosting.boot import _deferred_startup, _lifespan, app_builder
from sqlalchemy import text
from sqlmodel import Field


async def test_lifespan_resolves_pre_startup_and_inter_hook_fks(settings, monkeypatch) -> None:
    """Pre-startup and per-hook resolution let startup hooks flush late-registered models."""
    p_name, pre_name, hook_name = "new01_ls_p", "new01_ls_pre", "new01_ls_hook"
    p_base = create_module_base(p_name)
    pre_base = create_module_base(pre_name)
    hook_base = create_module_base(hook_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    models: dict[str, type] = {}

    class _ProviderMod(ModuleBase):
        meta = ModuleMeta(name="New01Provider", route_prefix="/api/n1pr", view_prefix="/n1pr")

        async def on_startup(self, app) -> None:
            # Flush model registered between create_app() and lifespan entry (pre-startup pass).
            async with app.state.sm.db.session_factory() as session:
                parent = models["parent"](name="pre")
                session.add(parent)
                await session.flush()
                session.add(models["pre_child"](parent_id=parent.id))
                await session.flush()
                await session.commit()

            class HookChild(hook_base, table=True):  # ty: ignore[unsupported-base]
                __tablename__ = "new01_ls_hook_child"
                id: int | None = Field(default=None, primary_key=True)
                parent_id: int = Field(foreign_key="new01_ls_parent.id")

            models["hook_child"] = HookChild

    class _ConsumerMod(ModuleBase):
        meta = ModuleMeta(
            name="New01Consumer",
            route_prefix="/api/n1co",
            view_prefix="/n1co",
            depends_on=("New01Provider",),
        )

        async def on_startup(self, app) -> None:
            # Flush model registered during _ProviderMod.on_startup (inter-hook pass).
            async with app.state.sm.db.session_factory() as session:
                parent = models["parent"](name="inter")
                session.add(parent)
                await session.flush()
                session.add(models["hook_child"](parent_id=parent.id))
                await session.flush()
                await session.commit()

    try:

        class LsParent(p_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_ls_parent"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        models["parent"] = LsParent
        await create_parent_child_tables(db_state.engine, "new01_ls_parent", "new01_ls_pre_child")
        async with db_state.engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE new01_ls_hook_child ("
                    "id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER NOT NULL REFERENCES new01_ls_parent(id))"
                )
            )
        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_ProviderMod(), _ConsumerMod()]
        )
        monkeypatch.setattr(
            _lifespan, "migration_status", AsyncMock(return_value={"is_current": True})
        )
        monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())
        app = app_builder.create_app(
            settings.model_copy(update={"multi_tenant": False}), database=db_state
        )

        # Registered after create_app() returns, before lifespan starts.
        class PreChild(pre_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_ls_pre_child"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="new01_ls_parent.id")

        models["pre_child"] = PreChild
        async with app.router.lifespan_context(app):
            assert "hook_child" in models
    finally:
        await db_state.engine.dispose()
        cleanup_bases((p_name, p_base), (pre_name, pre_base), (hook_name, hook_base))


async def test_deferred_startup_resolves_cross_module_fks(settings, monkeypatch) -> None:
    """Models first registered during deferred startup replay flush cleanly afterward."""
    p_name, c_name = "new01_def_p", "new01_def_c"
    p_base, c_base = create_module_base(p_name), create_module_base(c_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    state: dict[str, object] = {"attempts": 0}

    class _DeferredMod(ModuleBase):
        meta = ModuleMeta(name="New01Deferred", route_prefix="/api/n1df", view_prefix="/n1df")

        async def on_startup(self, app) -> None:
            state["attempts"] = int(state["attempts"]) + 1
            if state["attempts"] == 1:
                raise RuntimeError("tables not migrated yet")

            class DefChild(c_base, table=True):  # ty: ignore[unsupported-base]
                __tablename__ = "new01_def_child"
                id: int | None = Field(default=None, primary_key=True)
                parent_id: int = Field(foreign_key="new01_def_parent.id")

            state["child"] = DefChild

    try:

        class DefParent(p_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_def_parent"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        monkeypatch.setattr(app_builder, "discover_modules", lambda **kwargs: [_DeferredMod()])
        monkeypatch.setattr(
            _lifespan, "migration_status", AsyncMock(return_value={"is_current": False})
        )
        monkeypatch.setattr(_lifespan, "is_first_run", AsyncMock(return_value=True))
        monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())
        monkeypatch.setattr(_deferred_startup, "hydrate_settings_from_db", AsyncMock())
        monkeypatch.setattr(_deferred_startup, "check_data_compatibility", AsyncMock())
        monkeypatch.setattr(_deferred_startup, "persist_pending_secret_key", AsyncMock())

        app = app_builder.create_app(
            settings.model_copy(update={"multi_tenant": False}), database=db_state
        )
        async with app.router.lifespan_context(app):
            assert len(app.state.deferred_startup) == 1
            await create_parent_child_tables(db_state.engine, "new01_def_parent", "new01_def_child")
            await _deferred_startup.run_deferred_startup(app)
            assert app.state.deferred_startup_complete is True

            child_cls = state["child"]
            assert isinstance(child_cls, type)
            async with app.state.sm.db.session_factory() as session:
                parent = DefParent(name="replayed")
                session.add(parent)
                await session.flush()
                child = child_cls(parent_id=parent.id)
                session.add(child)
                await session.flush()
                await session.commit()
                assert child.id is not None
    finally:
        await db_state.engine.dispose()
        cleanup_bases((p_name, p_base), (c_name, c_base))


async def test_unchanged_startup_hooks_do_not_rescan_or_repeat_warnings(
    settings, monkeypatch, caplog
) -> None:
    """Startup hooks that register no models skip full rescans and do not duplicate warnings."""
    p_name, dis_name = "new01_noop_p", "new01_noop_disabled"
    p_base, dis_base = create_module_base(p_name), create_module_base(dis_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    class _NoopModA(ModuleBase):
        meta = ModuleMeta(name="New01NoopA", route_prefix="/api/n1na", view_prefix="/n1na")

    class _NoopModB(ModuleBase):
        meta = ModuleMeta(name="New01NoopB", route_prefix="/api/n1nb", view_prefix="/n1nb")

    calls = 0
    real_resolve = _metadata.resolve_cross_module_foreign_keys

    def counting_resolve(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_resolve(*args, **kwargs)

    try:

        class NoopParent(p_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_noop_parent"
            id: int | None = Field(default=None, primary_key=True)

        class DisabledBroken(dis_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_noop_dis_broken"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="new01_noop_parent.missing_col")

        monkeypatch.setattr(_metadata, "resolve_cross_module_foreign_keys", counting_resolve)
        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_NoopModA(), _NoopModB()]
        )
        monkeypatch.setattr(
            _lifespan, "migration_status", AsyncMock(return_value={"is_current": True})
        )
        monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())

        with caplog.at_level(logging.WARNING, logger="simple_module_db.schema._metadata"):
            app = app_builder.create_app(
                settings.model_copy(update={"multi_tenant": False}), database=db_state
            )
            async with app.router.lifespan_context(app):
                pass

        assert calls == 1
        warnings = [r for r in caplog.records if "new01_noop_dis_broken" in r.message]
        assert len(warnings) == 1
    finally:
        await db_state.engine.dispose()
        cleanup_bases((p_name, p_base), (dis_name, dis_base))
