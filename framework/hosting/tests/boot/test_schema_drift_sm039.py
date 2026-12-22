"""SM039 runs the project's own Alembic env against a database at head."""

from unittest.mock import Mock

import pytest
from alembic import command
from alembic.config import Config
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db.schema.alembic_attributes import DATABASE_URL_ATTRIBUTE
from simple_module_db.schema.drift import schema_drift
from sqlalchemy import Column, Integer, MetaData, String, Table


class _Contacts(ModuleBase):
    meta = ModuleMeta(name="Contacts")


@pytest.fixture
def project(tmp_path, monkeypatch):
    from simple_module_hosting.boot import migrations_env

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
        "def upgrade():\n    op.create_table('contacts_contact', sa.Column('id', sa.Integer))\n"
    )
    ini = tmp_path / "alembic.ini"
    ini.write_text(
        f"[alembic]\nscript_location = {scripts}\n"
        "[loggers]\nkeys = root\n[handlers]\nkeys = console\n[formatters]\nkeys = generic\n"
        "[logger_root]\nlevel = INFO\nhandlers = console\n"
        "[handler_console]\nclass = StreamHandler\nargs = (sys.stderr,)\nformatter = generic\n"
        "[formatter_generic]\nformat = %(message)s\n"
    )
    metadata = MetaData()
    table = Table("contacts_contact", metadata, Column("id", Integer))
    monkeypatch.setattr(migrations_env, "build_module_metadata", lambda _modules=None: metadata)
    monkeypatch.setattr(migrations_env, "ensure_db_extensions", Mock())
    monkeypatch.setattr(migrations_env, "discover_modules", list)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    url = f"sqlite+aiosqlite:///{tmp_path / 'app.db'}"
    config = Config(str(ini))
    config.attributes[DATABASE_URL_ATTRIBUTE] = url
    command.upgrade(config, "heads")
    return ini, url, table


def test_models_matching_the_database_have_no_drift(project):
    ini, url, _ = project

    assert schema_drift(url, ini) == []


def test_a_new_model_column_without_a_revision_is_reported(project):
    ini, url, table = project
    table.append_column(Column("nickname", String(50)))

    [diff] = schema_drift(url, ini)

    assert (diff.operation, diff.table, diff.column) == (
        "add_column",
        "contacts_contact",
        "nickname",
    )
    assert str(diff) == "add_column contacts_contact.nickname"


def test_drift_leaves_logging_and_stdout_alone(project, capsys):
    import logging

    ini, url, table = project
    table.append_column(Column("nickname", String(50)))
    root = logging.getLogger()

    def state():
        return list(root.handlers), root.level, logging.root.manager.disable

    before = state()

    schema_drift(url, ini)

    assert state() == before
    assert not capsys.readouterr().out.strip()


def test_doctor_names_the_module_and_the_runnable_command(project, monkeypatch):
    from simple_module_core.diagnostics._schema_drift import schema_drift_diagnostics

    ini, url, table = project
    table.append_column(Column("nickname", String(50)))
    table.append_column(Column("phone", String(20)))
    table.append_column(Column("fax", String(20)))
    table.append_column(Column("pager", String(20)))

    [found] = schema_drift_diagnostics([_Contacts()], url, ini)

    assert found.code == "SM039"
    assert found.module_name == "contacts"  # owner found by the table-name prefix
    assert "add_column contacts_contact.nickname" in found.message
    assert "and 1 more" in found.message
    assert 'smpy migrations new contacts -m "' in found.suggestion


def test_the_comparison_does_not_write_extensions_to_the_database(project):
    from simple_module_hosting.boot import migrations_env

    ini, url, _ = project
    migrations_env.ensure_db_extensions.assert_called_once()  # the fixture's upgrade

    schema_drift(url, ini)

    migrations_env.ensure_db_extensions.assert_called_once()
