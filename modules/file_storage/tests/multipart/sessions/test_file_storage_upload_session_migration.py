"""Migration c2d8f4a91e30 downgrade guard for active tagged upload sessions (#1285)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_upload_session_owner_module_migration_downgrade_guard(tmp_path: Path) -> None:
    """Downgrading c2d8f4a91e30 refuses active tagged sessions and allows untagged ones."""
    mig_path = (
        Path(__file__).resolve().parents[5]
        / "host/migrations/versions/c2d8f4a91e30_file_storage_upload_session_owner_module.py"
    )
    spec = importlib.util.spec_from_file_location("upload_session_owner_mig", mig_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'mig.db'}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TABLE file_storage_upload_session ("
                "id TEXT PRIMARY KEY, status TEXT NOT NULL, owner_module TEXT)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO file_storage_upload_session (id, status, owner_module) "
                "VALUES ('1', 'active', 'kuri')"
            )
        )
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx), pytest.raises(RuntimeError, match="owner_module"):
            mod.downgrade()

        conn.execute(
            sa.text("UPDATE file_storage_upload_session SET status = 'completed' WHERE id = '1'")
        )
        conn.execute(
            sa.text(
                "INSERT INTO file_storage_upload_session (id, status, owner_module) "
                "VALUES ('2', 'active', NULL)"
            )
        )
        with Operations.context(ctx):
            mod.downgrade()
        cols = [c["name"] for c in sa.inspect(conn).get_columns("file_storage_upload_session")]
        assert "owner_module" not in cols
    engine.dispose()


def test_upload_session_owner_module_migration_refuses_offline_downgrade() -> None:
    mig_path = (
        Path(__file__).resolve().parents[5]
        / "host/migrations/versions/c2d8f4a91e30_file_storage_upload_session_owner_module.py"
    )
    spec = importlib.util.spec_from_file_location("upload_session_owner_mig_offline", mig_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ctx = MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True})
    with Operations.context(ctx), pytest.raises(RuntimeError, match="Offline downgrade"):
        mod.downgrade()
