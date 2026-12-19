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


def test_runner_rejects_colliding_alias_and_prefers_normalized_package_over_meta(monkeypatch):
    import pytest
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_db.models import base as base_mod
    from simple_module_db.models.base import create_module_base
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    flat_base = create_module_base("acme_billing")
    ns_sales_base = create_module_base("acme_sales_ops")
    legacy_sales_base = create_module_base("sales_ops")
    try:
        flat_tbl = Table("flat_only", flat_base.metadata, Column("id", Integer))
        ns_sales_tbl = Table("ns_sales_tbl", ns_sales_base.metadata, Column("id", Integer))
        legacy_sales_tbl = Table(
            "legacy_sales_tbl", legacy_sales_base.metadata, Column("id", Integer)
        )
        metadata = MetaData()
        flat_tbl.to_metadata(metadata)
        ns_sales_tbl.to_metadata(metadata)
        legacy_sales_tbl.to_metadata(metadata)

        class _NsBilling(ModuleBase):
            meta = ModuleMeta(name="Billing", route_prefix="/api/nsb", view_prefix="/nsb")

        class _FlatBilling(ModuleBase):
            meta = ModuleMeta(name="FlatBilling", route_prefix="/api/fb", view_prefix="/fb")

        class _SalesOps(ModuleBase):
            meta = ModuleMeta(name="SalesOps", route_prefix="/api/so", view_prefix="/so")

        class _LegacySales(ModuleBase):
            meta = ModuleMeta(name="sales_ops", route_prefix="/api/ls", view_prefix="/ls")

        _NsBilling.__module__ = "acme.billing.module"
        _FlatBilling.__module__ = "acme_billing.module"
        _SalesOps.__module__ = "acme.sales_ops.module"
        _LegacySales.__module__ = "legacy.module"

        monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
        monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
        monkeypatch.setattr(
            migrations_env,
            "discover_modules",
            lambda strict=False: [_NsBilling(), _FlatBilling(), _SalesOps(), _LegacySales()],
        )

        def run(target: str):
            monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", target)
            context = Mock()
            context.config = Config()
            context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = (
                "sqlite+aiosqlite:///:memory:"
            )
            context.is_offline_mode.return_value = True
            context.begin_transaction.return_value = nullcontext()
            migrations_env.run_migrations(context)
            return context.configure.call_args.kwargs["include_object"]

        with pytest.raises(ValueError, match="Ambiguous migration table ownership"):
            run("billing")

        # If the target also owns an unambiguous metadata-named base, it takes precedence.
        billing_meta_base = create_module_base("billing")
        try:
            Table(
                "billing_meta_tbl", billing_meta_base.metadata, Column("id", Integer)
            ).to_metadata(metadata)
            billing_include = run("billing")
            assert billing_include(
                metadata.tables["billing_meta_tbl"], "billing_meta_tbl", "table", False, None
            )
            assert not billing_include(
                metadata.tables["flat_only"], "flat_only", "table", False, None
            )
        finally:
            base_mod._base_cache.pop("billing", None)
            if billing_meta_base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(billing_meta_base)

        include_object = run("acme_sales_ops")
        assert include_object(metadata.tables["ns_sales_tbl"], "ns_sales_tbl", "table", False, None)
        assert not include_object(
            metadata.tables["legacy_sales_tbl"], "legacy_sales_tbl", "table", False, None
        )
    finally:
        for name, base in (
            ("acme_billing", flat_base),
            ("acme_sales_ops", ns_sales_base),
            ("sales_ops", legacy_sales_base),
        ):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)


def test_runner_scopes_identical_table_names_in_distinct_schemas(monkeypatch):
    """Schema-qualified tables with the same bare name stay isolated by (schema, name) key."""
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_db.models import base as base_mod
    from simple_module_db.models.base import create_module_base
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    billing_base = create_module_base("sc_billing")
    inventory_base = create_module_base("sc_inventory")
    try:
        billing_tbl = Table("item", billing_base.metadata, Column("id", Integer), schema="billing")
        inventory_tbl = Table(
            "item", inventory_base.metadata, Column("id", Integer), schema="inventory"
        )
        metadata = MetaData()
        billing_tbl.to_metadata(metadata)
        inventory_tbl.to_metadata(metadata)

        class _BillingMod(ModuleBase):
            meta = ModuleMeta(name="ScBilling", route_prefix="/api/scb", view_prefix="/scb")

        class _InventoryMod(ModuleBase):
            meta = ModuleMeta(name="ScInventory", route_prefix="/api/sci", view_prefix="/sci")

        _BillingMod.__module__ = "sc_billing.module"
        _InventoryMod.__module__ = "sc_inventory.module"
        monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
        monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
        monkeypatch.setattr(
            migrations_env,
            "discover_modules",
            lambda strict=False: [_BillingMod(), _InventoryMod()],
        )
        monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", "sc_billing")

        context = Mock()
        context.config = Config()
        context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = "sqlite+aiosqlite:///:memory:"
        context.is_offline_mode.return_value = True
        context.begin_transaction.return_value = nullcontext()
        migrations_env.run_migrations(context)

        include_object = context.configure.call_args.kwargs["include_object"]
        b_tbl = metadata.tables["billing.item"]
        i_tbl = metadata.tables["inventory.item"]
        assert include_object(b_tbl, "item", "table", False, None)
        assert not include_object(i_tbl, "item", "table", False, None)
        assert include_object(b_tbl.c.id, "id", "column", False, None)
        assert not include_object(i_tbl.c.id, "id", "column", False, None)
    finally:
        for name, base in (("sc_billing", billing_base), ("sc_inventory", inventory_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)
