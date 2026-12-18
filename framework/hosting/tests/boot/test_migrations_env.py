"""Public Alembic runner, including SQL-only execution and autogenerate hooks."""

from contextlib import nullcontext
from io import StringIO
from unittest.mock import Mock

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Column, Integer, MetaData, Table


@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
@pytest.mark.parametrize("locked", [True, False], ids=["wizard", "cli"])
def test_runner_uses_target_url_and_shared_hooks(tmp_path, monkeypatch, offline, locked):
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    scripts = tmp_path / "migrations"
    (scripts / "versions").mkdir(parents=True)
    (scripts / "env.py").write_text(
        "from alembic import context\n"
        "from simple_module_hosting.boot.migrations_env import run_migrations\n"
        "run_migrations(context)\n"
    )
    (scripts / "versions/initial.py").write_text(
        "from alembic import op\nimport sqlalchemy as sa\n"
        "revision = 'initial'\ndown_revision = None\n"
        "def upgrade():\n    op.create_table('marker', sa.Column('id', sa.Integer))\n"
    )
    metadata = MetaData()
    Table("marker", metadata, Column("id", Integer))
    monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
    extensions = Mock()
    monkeypatch.setattr(migrations_env, "ensure_db_extensions", extensions)
    modules = []
    discover = Mock(return_value=modules)
    monkeypatch.setattr(migrations_env, "discover_modules", discover)
    output = StringIO()
    config = Config(output_buffer=output)
    config.set_main_option("script_location", str(scripts))
    database = tmp_path / "target.db"
    url = f"sqlite+aiosqlite:///{database}"
    if locked:
        config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = url
    monkeypatch.setenv("SM_DATABASE_URL", "invalid://must-not-be-used" if locked else url)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    command.upgrade(config, "heads", sql=offline)
    discover.assert_called_once_with()
    if offline:
        assert "CREATE TABLE marker" in output.getvalue()
        assert not database.exists()
        extensions.assert_called_once_with(None, modules)
    else:
        assert database.exists()
        assert extensions.call_args.args[0].dialect.name == "sqlite"
        assert extensions.call_args.args[1] is modules
        command.check(config)


def test_runner_configures_autogenerate_hooks(monkeypatch):
    from simple_module_hosting.boot import migrations_env

    metadata = MetaData()
    Table("owned", metadata, Column("id", Integer))
    monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
    monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
    monkeypatch.setattr(migrations_env, "discover_modules", list)
    context = Mock()
    context.config = Config()
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = "sqlite+aiosqlite:///:memory:"
    context.is_offline_mode.return_value = True
    context.begin_transaction.return_value = nullcontext()
    migrations_env.run_migrations(context)
    options = context.configure.call_args.kwargs
    assert options["target_metadata"] is metadata
    assert options["include_object"](metadata.tables["owned"], "owned", "table", False, None)
    assert not options["include_object"](None, "unowned", "table", True, None)
    assert options["render_item"] is migrations_env.render_item
    assert callable(options["process_revision_directives"])


@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
def test_runner_rejects_unsupported_dialect_without_credentials(monkeypatch, offline):
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: MetaData())
    monkeypatch.setattr(migrations_env, "discover_modules", list)
    context = Mock()
    context.config = Config()
    context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = (
        "mysql+aiomysql://user:hidden-password@host/db"
    )
    context.is_offline_mode.return_value = offline
    with pytest.raises(ValueError, match="mysql") as error:
        migrations_env.run_migrations(context)
    assert "hidden-password" not in str(error.value)


def test_runner_scopes_include_object_when_target_module_has_tables(monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_db.models import base as base_mod
    from simple_module_db.models.base import create_module_base
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    clients_base = create_module_base("dx08_clients")
    invoices_base = create_module_base("dx08_invoices")

    try:
        clients_tbl = Table("dx08_clients_client", clients_base.metadata, Column("id", Integer))
        invoices_tbl = Table("dx08_invoices_invoice", invoices_base.metadata, Column("id", Integer))

        metadata = MetaData()
        clients_tbl.to_metadata(metadata)
        invoices_tbl.to_metadata(metadata)

        class _ClientsMod(ModuleBase):
            meta = ModuleMeta(name="Dx08Clients", route_prefix="/api/dx08c", view_prefix="/dx08c")

        _ClientsMod.__module__ = "dx08_clients.module"
        discover = Mock(return_value=[_ClientsMod()])
        monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
        monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
        monkeypatch.setattr(migrations_env, "discover_modules", discover)
        monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", "dx08_clients")

        context = Mock()
        context.config = Config()
        context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = "sqlite+aiosqlite:///:memory:"
        context.is_offline_mode.return_value = True
        context.begin_transaction.return_value = nullcontext()

        migrations_env.run_migrations(context)
        discover.assert_called_once_with(strict=True)
        include_object = context.configure.call_args.kwargs["include_object"]
        assert include_object(
            metadata.tables["dx08_clients_client"], "dx08_clients_client", "table", False, None
        )
        assert not include_object(
            metadata.tables["dx08_invoices_invoice"], "dx08_invoices_invoice", "table", False, None
        )
    finally:
        for name, base in (("dx08_clients", clients_base), ("dx08_invoices", invoices_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)


def test_runner_scopes_namespaced_module_tables(monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_db.models import base as base_mod
    from simple_module_db.models.base import create_module_base
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    billing_base = create_module_base("acme.billing")
    other_base = create_module_base("billing")

    try:
        billing_tbl = Table("acme_billing_item", billing_base.metadata, Column("id", Integer))
        other_tbl = Table("billing_other_item", other_base.metadata, Column("id", Integer))

        metadata = MetaData()
        billing_tbl.to_metadata(metadata)
        other_tbl.to_metadata(metadata)

        class _BillingMod(ModuleBase):
            meta = ModuleMeta(name="Billing", route_prefix="/api/billing", view_prefix="/billing")

        class _OtherMod(ModuleBase):
            meta = ModuleMeta(
                name="OtherBilling", route_prefix="/api/obilling", view_prefix="/obilling"
            )

        _BillingMod.__module__ = "acme.billing.module"
        _OtherMod.__module__ = "billing.module"
        monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
        monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
        monkeypatch.setattr(
            migrations_env, "discover_modules", lambda strict=False: [_BillingMod(), _OtherMod()]
        )
        monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", "acme_billing")

        context = Mock()
        context.config = Config()
        context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = "sqlite+aiosqlite:///:memory:"
        context.is_offline_mode.return_value = True
        context.begin_transaction.return_value = nullcontext()

        migrations_env.run_migrations(context)
        include_object = context.configure.call_args.kwargs["include_object"]
        assert include_object(
            metadata.tables["acme_billing_item"], "acme_billing_item", "table", False, None
        )
        assert not include_object(
            metadata.tables["billing_other_item"], "billing_other_item", "table", False, None
        )
    finally:
        for name, base in (("acme.billing", billing_base), ("billing", other_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)


def test_runner_keeps_unfiltered_include_object_for_initial_or_tableless_target(monkeypatch):
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    metadata = MetaData()
    Table("owned", metadata, Column("id", Integer))
    Table("other", metadata, Column("id", Integer))
    monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
    monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
    monkeypatch.setattr(migrations_env, "discover_modules", lambda strict=False: [])
    monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", "initial")

    context = Mock()
    context.config = Config()
    context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = "sqlite+aiosqlite:///:memory:"
    context.is_offline_mode.return_value = True
    context.begin_transaction.return_value = nullcontext()

    migrations_env.run_migrations(context)
    include_object = context.configure.call_args.kwargs["include_object"]
    assert include_object(metadata.tables["owned"], "owned", "table", False, None)
    assert include_object(metadata.tables["other"], "other", "table", False, None)


def test_runner_scopes_schema_qualified_tables(monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_db.models import base as base_mod
    from simple_module_db.models.base import create_module_base
    from simple_module_hosting.boot import migrations_env
    from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

    orders_base = create_module_base("dx08_schema_orders")
    other_base = create_module_base("dx08_schema_other")
    try:
        orders_tbl = Table(
            "dx08_orders_item", orders_base.metadata, Column("id", Integer), schema="public"
        )
        other_tbl = Table("dx08_other_item", other_base.metadata, Column("id", Integer))

        metadata = MetaData()
        orders_tbl.to_metadata(metadata)
        other_tbl.to_metadata(metadata)

        class _OrdersMod(ModuleBase):
            meta = ModuleMeta(
                name="Dx08SchemaOrders", route_prefix="/api/dx08so", view_prefix="/dx08so"
            )

        _OrdersMod.__module__ = "dx08_schema_orders.module"
        monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
        monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
        monkeypatch.setattr(migrations_env, "discover_modules", lambda strict=False: [_OrdersMod()])
        monkeypatch.setenv("SM_MIGRATION_TARGET_MODULE", "dx08_schema_orders")

        context = Mock()
        context.config = Config()
        context.config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE] = "sqlite+aiosqlite:///:memory:"
        context.is_offline_mode.return_value = True
        context.begin_transaction.return_value = nullcontext()

        migrations_env.run_migrations(context)
        include_object = context.configure.call_args.kwargs["include_object"]
        assert include_object(
            metadata.tables["public.dx08_orders_item"], "dx08_orders_item", "table", False, None
        )
        assert not include_object(
            metadata.tables["dx08_other_item"], "dx08_other_item", "table", False, None
        )
    finally:
        for name, base in (("dx08_schema_orders", orders_base), ("dx08_schema_other", other_base)):
            base_mod._base_cache.pop(name, None)
            if base in base_mod.all_module_bases:
                base_mod.all_module_bases.remove(base)
