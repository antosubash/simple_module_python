"""Regression tests for runtime cross-module FK resolution and hosting deps (#1466)."""

from __future__ import annotations

import importlib.metadata
import inspect
import tomllib
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.params import Form as FormParam
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db import init_db
from simple_module_db.models import base as base_mod
from simple_module_db.models.base import create_module_base
from simple_module_hosting.boot import _lifespan, app_builder
from simple_module_hosting.i18n import i18n_routes
from sqlalchemy import text
from sqlmodel import Field, select


def _cleanup_bases(*pairs: tuple[str, type]) -> None:
    for name, base in pairs:
        base_mod._base_cache.pop(name, None)
        if base in base_mod.all_module_bases:
            base_mod.all_module_bases.remove(base)


async def test_create_app_resolves_cross_module_foreign_keys_at_runtime(
    settings, monkeypatch
) -> None:
    """create_app binds cross-module FKs without _create_all_tables so ORM flushes succeed."""
    parent_name = "new01_boot_parent"
    child_name = "new01_boot_child"
    parent_base = create_module_base(parent_name)
    child_base = create_module_base(child_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")

    class _ParentMod(ModuleBase):
        meta = ModuleMeta(name="New01Parent", route_prefix="/api/new01-p", view_prefix="/new01-p")

    class _ChildMod(ModuleBase):
        meta = ModuleMeta(
            name="New01Child",
            route_prefix="/api/new01-c",
            view_prefix="/new01-c",
            depends_on=("New01Parent",),
        )

    try:

        class New01ParentItem(parent_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_boot_parent_item"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        class New01ChildItem(child_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_boot_child_item"
            id: int | None = Field(default=None, primary_key=True)
            parent_id: int = Field(foreign_key="new01_boot_parent_item.id")

        async with db_state.engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE new01_boot_parent_item "
                    "(id INTEGER PRIMARY KEY, name VARCHAR NOT NULL)"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE new01_boot_child_item "
                    "(id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER NOT NULL REFERENCES new01_boot_parent_item(id))"
                )
            )

        monkeypatch.setattr(
            app_builder, "discover_modules", lambda **kwargs: [_ParentMod(), _ChildMod()]
        )
        boot_settings = settings.model_copy(update={"multi_tenant": False})
        app = app_builder.create_app(boot_settings, database=db_state)

        assert set(parent_base.metadata.tables) == {"new01_boot_parent_item"}
        assert set(child_base.metadata.tables) == {"new01_boot_child_item"}

        async with app.state.sm.db.session_factory() as session:
            parent = New01ParentItem(name="acme")
            session.add(parent)
            await session.flush()
            assert parent.id is not None

            child = New01ChildItem(parent_id=parent.id)
            session.add(child)
            await session.flush()
            await session.commit()

            loaded = (
                await session.execute(
                    select(New01ChildItem).where(New01ChildItem.parent_id == parent.id)
                )
            ).scalar_one()
            assert loaded.id == child.id
    finally:
        await db_state.engine.dispose()
        _cleanup_bases((parent_name, parent_base), (child_name, child_base))


async def test_lifespan_resolves_late_cross_module_foreign_keys(settings, monkeypatch) -> None:
    """Cross-module models imported after create_app() are resolved during lifespan startup."""
    parent_name = "new01_late_parent"
    child_name = "new01_late_child"
    parent_base = create_module_base(parent_name)
    child_base = create_module_base(child_name)
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    models: dict[str, type] = {}

    class _LateMod(ModuleBase):
        meta = ModuleMeta(name="New01Late", route_prefix="/api/new01-l", view_prefix="/new01-l")

        async def on_startup(self, app) -> None:
            class New01LateChild(child_base, table=True):  # ty: ignore[unsupported-base]
                __tablename__ = "new01_late_child_item"
                id: int | None = Field(default=None, primary_key=True)
                parent_id: int = Field(foreign_key="new01_late_parent_item.id")

            models["child"] = New01LateChild

    try:

        class New01LateParent(parent_base, table=True):  # ty: ignore[unsupported-base]
            __tablename__ = "new01_late_parent_item"
            id: int | None = Field(default=None, primary_key=True)
            name: str

        async with db_state.engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE new01_late_parent_item "
                    "(id INTEGER PRIMARY KEY, name VARCHAR NOT NULL)"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE new01_late_child_item "
                    "(id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER NOT NULL REFERENCES new01_late_parent_item(id))"
                )
            )

        monkeypatch.setattr(app_builder, "discover_modules", lambda **kwargs: [_LateMod()])
        monkeypatch.setattr(
            _lifespan, "migration_status", AsyncMock(return_value={"is_current": True})
        )
        monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())

        boot_settings = settings.model_copy(update={"multi_tenant": False})
        app = app_builder.create_app(boot_settings, database=db_state)

        async with app.router.lifespan_context(app):
            child_cls = models["child"]
            async with app.state.sm.db.session_factory() as session:
                parent = New01LateParent(name="late")
                session.add(parent)
                await session.flush()
                assert parent.id is not None

                child = child_cls(parent_id=parent.id)
                session.add(child)
                await session.flush()
                await session.commit()
                assert child.id is not None
    finally:
        await db_state.engine.dispose()
        _cleanup_bases((parent_name, parent_base), (child_name, child_base))


def test_hosting_declares_python_multipart_dependency() -> None:
    """simple_module_hosting declares python-multipart because i18n_routes uses Form(...)."""
    sig = inspect.signature(i18n_routes.set_locale)
    assert isinstance(sig.parameters["locale"].default, FormParam)

    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    assert any(dep.lower().startswith("python-multipart") for dep in deps)

    requires = importlib.metadata.requires("simple_module_hosting") or []
    assert any(
        req.lower().startswith("python-multipart") and "extra ==" not in req for req in requires
    )
