"""Regression tests for scaffolded module models (DX-11) and service (DX-12)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from simple_module_cli.scaffold.scaffolding import create_module
from simple_module_db.engine.session import init_db
from simple_module_db.models.listeners import register_listeners
from sqlalchemy.orm import configure_mappers
from sqlalchemy.pool import StaticPool


def _import_from(dest: Path, module_name: str, monkeypatch):
    monkeypatch.syspath_prepend(str(dest))
    return importlib.import_module(module_name)


def _clear_sys_modules(prefix: str) -> None:
    for name in list(sys.modules):
        if name == prefix or name.startswith(f"{prefix}."):
            sys.modules.pop(name, None)


def test_scaffolded_models_omit_future_annotations_and_configure_relationships(
    tmp_path: Path, monkeypatch
) -> None:
    """DX-11: removing ``from __future__ import annotations`` lets SQLModel
    ``Relationship(back_populates=...)`` forward refs configure cleanly."""
    dest = create_module(tmp_path / "dx11_orders", name="dx11_orders")
    models_path = dest / "dx11_orders" / "models.py"
    original = models_path.read_text(encoding="utf-8")
    assert "from __future__ import annotations" not in original

    patched = original.replace(
        "from sqlmodel import Field",
        "from sqlmodel import Field, Relationship",
    )
    patched += (
        "\n    items: list['Dx11OrderItem'] = Relationship(back_populates='order')\n"
        "\n\n"
        "class Dx11OrderItem(Base, table=True):\n"
        "    __tablename__ = 'dx11_orders_dx11_order_item'\n"
        "    id: int | None = Field(default=None, primary_key=True)\n"
        "    order_id: int | None = Field(default=None, foreign_key=f'{TABLE_DX11_ORDER}.id')\n"
        "    order: Dx11Order | None = Relationship(back_populates='items')\n"
    )
    models_path.write_text(patched, encoding="utf-8")

    try:
        mod = _import_from(dest, "dx11_orders.models", monkeypatch)
        configure_mappers()
        assert mod.Dx11Order.__mapper__.relationships["items"].mapper.class_ is mod.Dx11OrderItem
    finally:
        _clear_sys_modules("dx11_orders")


async def test_scaffolded_service_hides_soft_deleted_item_in_same_session(
    tmp_path: Path, monkeypatch
) -> None:
    """DX-12: ``select(...).where(...)`` + ``flush()`` ensures ``SoftDeleteMixin``
    hides a deleted item immediately within the same session."""
    dest = create_module(tmp_path / "dx12_items", name="dx12_items")
    models_path = dest / "dx12_items" / "models.py"
    models_text = models_path.read_text(encoding="utf-8")
    models_text = models_text.replace(
        "from simple_module_db.models.mixins import AuditMixin",
        "from simple_module_db.models.mixins import AuditMixin, SoftDeleteMixin",
    ).replace(
        "class Dx12Item(Base, AuditMixin, table=True):",
        "class Dx12Item(Base, AuditMixin, SoftDeleteMixin, table=True):",
    )
    models_path.write_text(models_text, encoding="utf-8")

    try:
        models_mod = _import_from(dest, "dx12_items.models", monkeypatch)
        schemas_mod = importlib.import_module("dx12_items.contracts.schemas")
        service_mod = importlib.import_module("dx12_items.web.service")

        db_state = init_db("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
        try:
            register_listeners(db_state)
            async with db_state.engine.begin() as conn:
                await conn.run_sync(models_mod.Base.metadata.create_all)

            async with db_state.session_factory() as session:
                svc = service_mod.Dx12ItemService(session)
                created = await svc.create(schemas_mod.Dx12ItemCreate(name="Widget"))
                assert created.id is not None

                assert await svc.delete(created.id) is True
                assert await svc.get_by_id(created.id) is None
                assert await svc.get_all() == []
                assert await svc.update(created.id, schemas_mod.Dx12ItemUpdate(name="New")) is None
                assert await svc.delete(created.id) is False
        finally:
            await db_state.engine.dispose()
    finally:
        _clear_sys_modules("dx12_items")
