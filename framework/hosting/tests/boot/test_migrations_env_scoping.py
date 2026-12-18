"""Collision tests for migration scoping with overlapping namespaced packages (#1466)."""

from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import Mock

from alembic.config import Config
from sqlalchemy import Column, Integer, MetaData, Table


def test_runner_separates_namespaced_and_underscored_packages(monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_db.models import base as base_mod
    from simple_module_db.models.base import create_module_base
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    ns_base = create_module_base("acme.billing")
    flat_base = create_module_base("acme_billing")
    try:
        ns_tbl = Table("ns_billing_item", ns_base.metadata, Column("id", Integer))
        flat_tbl = Table("flat_billing_item", flat_base.metadata, Column("id", Integer))
        metadata = MetaData()
        ns_tbl.to_metadata(metadata)
        flat_tbl.to_metadata(metadata)

        class _NsMod(ModuleBase):
            meta = ModuleMeta(name="Billing", route_prefix="/api/ns", view_prefix="/ns")

        class _FlatMod(ModuleBase):
            meta = ModuleMeta(name="FlatBilling", route_prefix="/api/flat", view_prefix="/flat")

        _NsMod.__module__ = "acme.billing.module"
        _FlatMod.__module__ = "acme_billing.module"
        monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
        monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
        monkeypatch.setattr(
            migrations_env, "discover_modules", lambda strict=False: [_NsMod(), _FlatMod()]
        )

        for target, expected, excluded in (
            ("billing", "ns_billing_item", "flat_billing_item"),
            ("acme_billing", "flat_billing_item", "ns_billing_item"),
        ):
            monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", target)
            context = Mock()
            context.config = Config()
            context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = (
                "sqlite+aiosqlite:///:memory:"
            )
            context.is_offline_mode.return_value = True
            context.begin_transaction.return_value = nullcontext()
            migrations_env.run_migrations(context)
            include_object = context.configure.call_args.kwargs["include_object"]
            assert include_object(metadata.tables[expected], expected, "table", False, None)
            assert not include_object(metadata.tables[excluded], excluded, "table", False, None)
    finally:
        for name, base in (("acme.billing", ns_base), ("acme_billing", flat_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)
