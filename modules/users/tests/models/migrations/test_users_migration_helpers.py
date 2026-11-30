"""Reusable migration helpers for apps upgrading ``simple_module_users`` (#1333)."""

import pytest
import sqlalchemy as sa
from alembic import op
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from users.contracts.migrations import (
    check_unique_oauth_identities,
    recreate_user_email_lower_index,
)


def test_check_unique_oauth_identities_allows_distinct_issuers():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users_user (id TEXT PRIMARY KEY, email TEXT)"))
            conn.execute(
                sa.text(
                    "CREATE TABLE users_oauth_account ("
                    "id TEXT PRIMARY KEY, user_id TEXT, oauth_name TEXT NOT NULL, "
                    "issuer TEXT NOT NULL, account_id TEXT NOT NULL)"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO users_oauth_account VALUES "
                    "('l1', 'u1', 'oidc', 'https://idp-a.example', 'sub-1'), "
                    "('l2', 'u2', 'oidc', 'https://idp-b.example', 'sub-1')"
                )
            )
            with Operations.context(MigrationContext.configure(conn)):
                check_unique_oauth_identities(op)
    finally:
        engine.dispose()


def test_check_unique_oauth_identities_rejects_same_issuer_duplicate():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users_user (id TEXT PRIMARY KEY, email TEXT)"))
            conn.execute(sa.text("INSERT INTO users_user VALUES ('u1', 'alice@example.com')"))
            conn.execute(
                sa.text(
                    "CREATE TABLE users_oauth_account ("
                    "id TEXT PRIMARY KEY, user_id TEXT, oauth_name TEXT NOT NULL, "
                    "issuer TEXT NOT NULL, account_id TEXT NOT NULL)"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO users_oauth_account VALUES "
                    "('l1', 'u1', 'oidc', 'https://idp-a.example', 'sub-1'), "
                    "('l2', 'u1', 'oidc', 'https://idp-a.example', 'sub-1')"
                )
            )
            with (
                Operations.context(MigrationContext.configure(conn)),
                pytest.raises(RuntimeError) as error,
            ):
                check_unique_oauth_identities(op)
            message = str(error.value)
            assert "(oauth_name, issuer, account_id)" in message
            assert "('oidc', 'https://idp-a.example', 'sub-1')" in message
            assert "alice@example.com" in message
            assert "l1" in message and "l2" in message
    finally:
        engine.dispose()


def test_check_unique_oauth_identities_distinguishes_conflicting_issuers():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users_user (id TEXT PRIMARY KEY, email TEXT)"))
            conn.execute(
                sa.text(
                    "INSERT INTO users_user VALUES ('u1', 'a@example.com'), ('u2', 'b@example.com')"
                )
            )
            conn.execute(
                sa.text(
                    "CREATE TABLE users_oauth_account ("
                    "id TEXT PRIMARY KEY, user_id TEXT, oauth_name TEXT NOT NULL, "
                    "issuer TEXT NOT NULL, account_id TEXT NOT NULL)"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO users_oauth_account VALUES "
                    "('l1', 'u1', 'oidc', 'https://idp-a.example', 'sub-1'), "
                    "('l2', 'u2', 'oidc', 'https://idp-a.example', 'sub-1'), "
                    "('l3', 'u1', 'oidc', 'https://idp-b.example', 'sub-1'), "
                    "('l4', 'u2', 'oidc', 'https://idp-b.example', 'sub-1')"
                )
            )
            with (
                Operations.context(MigrationContext.configure(conn)),
                pytest.raises(RuntimeError) as error,
            ):
                check_unique_oauth_identities(op)
            message = str(error.value)
            assert "('oidc', 'https://idp-a.example', 'sub-1')" in message
            assert "('oidc', 'https://idp-b.example', 'sub-1')" in message
    finally:
        engine.dispose()


def test_check_unique_oauth_identities_skips_when_offline_or_table_missing():
    # Offline (--sql) mode must not touch a bind.
    ctx = MigrationContext.configure(url="sqlite://", opts={"as_sql": True})
    with Operations.context(ctx):
        check_unique_oauth_identities(op)

    # Fresh DB without users_oauth_account is a no-op.
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            check_unique_oauth_identities(op)
    finally:
        engine.dispose()


def test_recreate_user_email_lower_index_partial_and_full():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users_user (email VARCHAR(320))"))
            conn.execute(
                sa.text(
                    "CREATE UNIQUE INDEX ix_users_user_email_lower ON users_user (lower(email))"
                )
            )
            with Operations.context(MigrationContext.configure(conn)):
                recreate_user_email_lower_index(op, partial=True)

            ddl = conn.scalar(
                sa.text("SELECT sql FROM sqlite_master WHERE name='ix_users_user_email_lower'")
            )
            assert ddl is not None
            assert "UNIQUE" in ddl.upper()
            assert "WHERE EMAIL IS NOT NULL" in ddl.upper()

            # Multiple NULL emails are allowed; case-variant non-null emails are rejected.
            conn.execute(sa.text("INSERT INTO users_user VALUES (NULL), (NULL), ('Alice@ex.com')"))
            with pytest.raises(IntegrityError):
                conn.execute(sa.text("INSERT INTO users_user VALUES ('alice@ex.com')"))

            # Downgrade path: recreate without WHERE predicate.
            conn.execute(sa.text("DELETE FROM users_user WHERE email IS NULL"))
            with Operations.context(MigrationContext.configure(conn)):
                recreate_user_email_lower_index(op, partial=False)

            ddl_full = conn.scalar(
                sa.text("SELECT sql FROM sqlite_master WHERE name='ix_users_user_email_lower'")
            )
            assert ddl_full is not None
            assert "UNIQUE" in ddl_full.upper()
            assert "WHERE" not in ddl_full.upper()
    finally:
        engine.dispose()


def test_recreate_user_email_lower_index_preserves_original_on_failure():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users_user (email VARCHAR(320))"))
            conn.execute(
                sa.text("CREATE INDEX ix_users_user_email_lower ON users_user (lower(email))")
            )
            conn.execute(
                sa.text(
                    "INSERT INTO users_user VALUES ('Alice@example.com'), ('alice@example.com')"
                )
            )
        with engine.connect() as conn:
            with (
                Operations.context(MigrationContext.configure(conn)),
                pytest.raises(IntegrityError),
            ):
                recreate_user_email_lower_index(op, partial=True)
            ddl = conn.scalar(
                sa.text("SELECT sql FROM sqlite_master WHERE name='ix_users_user_email_lower'")
            )
            assert ddl is not None
            assert "UNIQUE" not in ddl.upper()
    finally:
        engine.dispose()


def test_recreate_user_email_lower_index_rolls_back_with_enclosing_sqlite_transaction():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users_user (email VARCHAR(320))"))
            conn.execute(
                sa.text("CREATE INDEX ix_users_user_email_lower ON users_user (lower(email))")
            )
        with engine.connect() as conn:
            tx = conn.begin()
            with Operations.context(MigrationContext.configure(conn)):
                recreate_user_email_lower_index(op, partial=True)
            tx.rollback()
        with engine.connect() as conn:
            # Also verify a fresh connection (before autobegin) rolls back cleanly.
            with Operations.context(MigrationContext.configure(conn)):
                recreate_user_email_lower_index(op, partial=True)
            conn.rollback()
        with engine.connect() as conn:
            ddl = conn.scalar(
                sa.text("SELECT sql FROM sqlite_master WHERE name='ix_users_user_email_lower'")
            )
            assert ddl is not None
            assert "UNIQUE" not in ddl.upper()
            assert "WHERE" not in ddl.upper()
    finally:
        engine.dispose()


async def test_recreate_user_email_lower_index_rolls_back_with_aiosqlite_transaction():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE users_user (email VARCHAR(320))"))
            await conn.execute(
                sa.text("CREATE INDEX ix_users_user_email_lower ON users_user (lower(email))")
            )
        async with engine.connect() as conn:
            tx = await conn.begin()
            await conn.run_sync(lambda sync_conn: _run_recreate_in_context(sync_conn, partial=True))
            await tx.rollback()
        async with engine.connect() as conn:
            ddl = await conn.scalar(
                sa.text("SELECT sql FROM sqlite_master WHERE name='ix_users_user_email_lower'")
            )
            assert ddl is not None
            assert "UNIQUE" not in ddl.upper()
            assert "WHERE" not in ddl.upper()
    finally:
        await engine.dispose()


def _run_recreate_in_context(sync_conn: sa.Connection, *, partial: bool) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        recreate_user_email_lower_index(op, partial=partial)


def test_recreate_user_email_lower_index_survives_sqlite_batch_alter_roundtrip():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "CREATE TABLE users_user (id TEXT PRIMARY KEY, email VARCHAR(320) NOT NULL)"
                )
            )
            conn.execute(
                sa.text(
                    "CREATE UNIQUE INDEX ix_users_user_email_lower ON users_user (lower(email))"
                )
            )
            with Operations.context(MigrationContext.configure(conn)):
                with op.batch_alter_table("users_user") as batch:
                    batch.alter_column("email", existing_type=sa.String(length=320), nullable=True)
                recreate_user_email_lower_index(op, partial=True)

            conn.execute(sa.text("INSERT INTO users_user VALUES ('u1', NULL), ('u2', NULL)"))
            conn.execute(sa.text("DELETE FROM users_user WHERE email IS NULL"))

            with Operations.context(MigrationContext.configure(conn)):
                with op.batch_alter_table("users_user") as batch:
                    batch.alter_column("email", existing_type=sa.String(length=320), nullable=False)
                recreate_user_email_lower_index(op, partial=False)

            conn.execute(sa.text("INSERT INTO users_user VALUES ('u3', 'Bob@example.com')"))
            with pytest.raises(IntegrityError):
                conn.execute(sa.text("INSERT INTO users_user VALUES ('u4', 'bob@example.com')"))
    finally:
        engine.dispose()
