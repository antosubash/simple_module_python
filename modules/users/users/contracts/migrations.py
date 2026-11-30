"""Reusable Alembic migration helpers for hosts upgrading ``simple_module_users`` (#1333).

Module packages ship SQLModel models, not Alembic revisions, so downstream apps
autogenerate their own revisions when upgrading across framework versions.
These helpers package the prechecks and expression/partial-index updates that
Alembic autogenerate does not emit on its own.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from users.core.constants import DATA_COMPATIBILITY_REPORT_LIMIT
from users.core.data_compatibility import _oauth_identity_conflicts_scoped_query

_USER_TABLE = "users_user"
_OAUTH_TABLE = "users_oauth_account"
_EMAIL_LOWER_INDEX = "ix_users_user_email_lower"


def check_unique_oauth_identities(op: Any) -> None:
    """Fail with remediation details if duplicate OAuth links exist.

    Call this in your Alembic ``upgrade()`` before creating
    ``uq_users_oauth_account_identity``. Automatically checks
    ``(oauth_name, issuer, account_id)`` when ``users_oauth_account.issuer``
    exists, or ``(oauth_name, account_id)`` on pre-issuer schemas. No-op in
    offline (``--sql``) mode or when ``users_oauth_account`` does not exist yet.
    """
    if op.get_context().as_sql:
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(_OAUTH_TABLE):
        return
    has_issuer = any(col["name"] == "issuer" for col in inspector.get_columns(_OAUTH_TABLE))
    conflicts = (
        bind.execute(
            _oauth_identity_conflicts_scoped_query(has_issuer=has_issuer).limit(
                DATA_COMPATIBILITY_REPORT_LIMIT + 1
            )
        )
    ).all()
    listed: list[str] = []
    for row in conflicts[:DATA_COMPATIBILITY_REPORT_LIMIT]:
        if has_issuer:
            provider, issuer, account_id, user_id, email, link_id = row
            identity = f"({provider!r}, {issuer!r}, {account_id!r})"
        else:
            provider, account_id, user_id, email, link_id = row
            identity = f"({provider!r}, {account_id!r})"
        listed.append(f"{identity}: {email!r} (user {user_id}, link {link_id})")
    if len(conflicts) > DATA_COMPATIBILITY_REPORT_LIMIT:
        listed.append(
            f"More conflicting links exist; showing the first {DATA_COMPATIBILITY_REPORT_LIMIT}. "
            "Resolve them and rerun to list more."
        )
    if listed:
        scope = "(oauth_name, issuer, account_id)" if has_issuer else "(oauth_name, account_id)"
        raise RuntimeError(
            f"Cannot enforce unique OAuth identities {scope}:\n"
            + "\n".join(listed)
            + "\nBefore upgrading, open each affected user's admin Edit page in the previous "
            "app version (Users → user → Linked sign-ins → Remove) and remove the extra "
            "links, keeping one link per identity. Stop old workers and retry migrations. "
            "No links or users are removed automatically."
        )


def _apply_email_lower_index(op: Any, *, partial: bool) -> None:
    op.drop_index(_EMAIL_LOWER_INDEX, table_name=_USER_TABLE, if_exists=True)
    if partial:
        op.create_index(
            _EMAIL_LOWER_INDEX,
            _USER_TABLE,
            [sa.text("lower(email)")],
            unique=True,
            sqlite_where=sa.text("email IS NOT NULL"),
            postgresql_where=sa.text("email IS NOT NULL"),
        )
    else:
        op.create_index(
            _EMAIL_LOWER_INDEX,
            _USER_TABLE,
            [sa.text("lower(email)")],
            unique=True,
        )


def recreate_user_email_lower_index(op: Any, *, partial: bool = True) -> None:
    """Drop and recreate ``ix_users_user_email_lower`` portably on SQLite and PostgreSQL.

    Alembic autogenerate does not detect when an existing expression index
    becomes unique or gains a ``WHERE email IS NOT NULL`` partial predicate
    (reference revision ``d3e9a5b7c124``). Call with ``partial=True`` in
    ``upgrade()`` and ``partial=False`` in ``downgrade()`` — always **after**
    any ``op.batch_alter_table("users_user")`` block, because SQLite batch
    table rebuilds do not reflect expression indexes.

    In online mode the drop + create runs inside a savepoint so a failing
    ``CREATE UNIQUE INDEX`` (e.g. case-variant duplicate emails) leaves the
    previous index intact on SQLite as well as PostgreSQL.
    """
    if op.get_context().as_sql:
        _apply_email_lower_index(op, partial=partial)
        return
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and bind.in_transaction():
        # SQLAlchemy's default pysqlite driver opens a logical transaction
        # without emitting a physical BEGIN until DML runs. Without BEGIN,
        # releasing a savepoint commits the DDL immediately and defeats an
        # outer rollback if a later step in the same revision fails.
        raw = getattr(bind.connection, "dbapi_connection", None)
        if raw is not None and not getattr(raw, "in_transaction", True):
            bind.exec_driver_sql("BEGIN")
    with bind.begin_nested():
        _apply_email_lower_index(op, partial=partial)


__all__ = [
    "check_unique_oauth_identities",
    "recreate_user_email_lower_index",
]
