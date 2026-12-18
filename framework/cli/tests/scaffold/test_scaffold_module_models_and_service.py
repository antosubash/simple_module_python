"""Regression tests for scaffolded module models (DX-11) and service (DX-12)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from simple_module_cli.scaffold.scaffolding import create_module


def _run_in_isolated_python(dest: Path, script: str) -> None:
    """Run ``script`` in a subprocess so global SQLModel base registries stay clean."""
    env = {"PYTHONPATH": str(dest)}
    res = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert res.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_scaffolded_models_omit_future_annotations_and_configure_relationships(
    tmp_path: Path,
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

    _run_in_isolated_python(
        dest,
        (
            "from sqlalchemy.orm import configure_mappers\n"
            "import dx11_orders.models as mod\n"
            "configure_mappers()\n"
            "rel_cls = mod.Dx11Order.__mapper__.relationships['items'].mapper.class_\n"
            "assert rel_cls is mod.Dx11OrderItem\n"
        ),
    )


def test_scaffolded_service_hides_soft_deleted_item_in_same_session(tmp_path: Path) -> None:
    """DX-12: ``select(...).where(...)`` + ``flush()`` ensures ``SoftDeleteMixin``
    hides a deleted item immediately within the same session (even with identity-map
    caching and ``no_autoflush``)."""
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

    _run_in_isolated_python(
        dest,
        (
            "import asyncio\n"
            "from sqlalchemy.pool import StaticPool\n"
            "from simple_module_db.engine.session import init_db\n"
            "from simple_module_db.models.listeners import register_listeners\n"
            "import dx12_items.models as models_mod\n"
            "import dx12_items.contracts.schemas as schemas_mod\n"
            "import dx12_items.web.service as service_mod\n"
            "\n"
            "async def main():\n"
            "    db_state = init_db('sqlite+aiosqlite:///:memory:', poolclass=StaticPool)\n"
            "    try:\n"
            "        register_listeners(db_state)\n"
            "        async with db_state.engine.begin() as conn:\n"
            "            await conn.run_sync(models_mod.Base.metadata.create_all)\n"
            "        async with db_state.session_factory() as session:\n"
            "            svc = service_mod.Dx12ItemService(session)\n"
            "            created = await svc.create(schemas_mod.Dx12ItemCreate(name='Widget'))\n"
            "            assert created.id is not None\n"
            "            orm_entity = await session.get(models_mod.Dx12Item, created.id)\n"
            "            assert orm_entity is not None\n"
            "            assert await svc.delete(created.id) is True\n"
            "            assert orm_entity.is_deleted is True\n"
            "            with session.no_autoflush:\n"
            "                assert await svc.get_by_id(created.id) is None\n"
            "                assert await svc.get_all() == []\n"
            "                upd = schemas_mod.Dx12ItemUpdate(name='New')\n"
            "                assert await svc.update(created.id, upd) is None\n"
            "                assert await svc.delete(created.id) is False\n"
            "    finally:\n"
            "        await db_state.engine.dispose()\n"
            "\n"
            "asyncio.run(main())\n"
        ),
    )


def test_scaffolded_long_module_name_passes_ruff_and_ty(tmp_path: Path) -> None:
    """Long module names pass Ruff formatting and ``ty`` type-checking on ``service.py``."""
    bin_dir = Path(sys.executable).parent
    ruff = shutil.which("ruff") or str(bin_dir / "ruff")
    ty = shutil.which("ty") or str(bin_dir / "ty")
    dest = create_module(tmp_path / "inventory_adjustments", name="inventory_adjustments")
    service_py = dest / "inventory_adjustments" / "web" / "service.py"
    fmt = subprocess.run(
        [ruff, "format", "--check", str(service_py)],
        cwd=dest,
        capture_output=True,
        text=True,
        check=False,
    )
    assert fmt.returncode == 0, f"`ruff format --check` failed:\n{fmt.stdout}\n{fmt.stderr}"
    typecheck = subprocess.run(
        [
            ty,
            "check",
            "--python",
            sys.executable,
            "--extra-search-path",
            str(dest),
            str(service_py),
        ],
        cwd=dest,
        capture_output=True,
        text=True,
        check=False,
    )
    assert typecheck.returncode == 0, f"`ty check` failed:\n{typecheck.stdout}\n{typecheck.stderr}"
