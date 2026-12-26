"""The host's migration creates the module's actual schema, on SQLite and Postgres."""

from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError


def _migration():
    path = Path("host/migrations/versions/c7e4a9d1f852_next_identity_initial_schema.py")
    spec = spec_from_file_location("next_identity_migration", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_roundtrip():
    revision = _migration()
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        revision.upgrade()
        insert = sa.text(
            "INSERT INTO next_identity_user (id, issuer, subject, email) "
            "VALUES (:id, :iss, 'u', '')"
        )
        conn.execute(insert, {"id": "1", "iss": "https://one"})
        conn.execute(insert, {"id": "2", "iss": "https://two"})
        with pytest.raises(IntegrityError):
            conn.execute(insert, {"id": "3", "iss": "https://one"})
        session = sa.inspect(conn).get_columns("next_identity_session")
        assert {c["name"] for c in session} == {"key", "value", "expires_at"}
        revision.downgrade()
        assert not sa.inspect(conn).get_table_names()


def test_postgres_ddl():
    output = StringIO()
    with Operations.context(
        MigrationContext.configure(
            dialect=postgresql.dialect(), opts={"as_sql": True, "output_buffer": output}
        )
    ):
        _migration().upgrade()
    sql = output.getvalue()
    assert "UUID" in sql
    assert "BIGINT" in sql
    assert "TIMESTAMP WITH TIME ZONE" in sql
    assert "UNIQUE (issuer, subject)" in sql
