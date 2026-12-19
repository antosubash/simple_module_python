"""Schema construction for the plugin's app fixtures.

Split out of :mod:`simple_module_test.app.fixtures` so that module declares
fixtures and this one holds the machinery underneath them: importing every
installed module's models, resolving the migration heads, creating the tables
and stamping ``alembic_version`` so the boot-time migration check passes.
"""

from __future__ import annotations

import importlib
from contextlib import ExitStack
from functools import lru_cache
from types import SimpleNamespace

from simple_module_core.modules.discovery import discover_modules
from simple_module_db.models.base import all_module_bases
from simple_module_db.schema._metadata import (
    import_module_models,
    resolve_foreign_keys_if_changed,
)

_fk_resolution_state = SimpleNamespace()


@lru_cache(maxsize=1)
def _ensure_models_imported() -> None:
    """Import all module models so all_module_bases is populated (cached)."""
    import_module_models(discover_modules(), import_module=importlib.import_module)


_heads_cache: tuple[str, ...] | None = None


def _alembic_heads() -> tuple[str, ...]:
    """Head revisions — cannot change within a pytest run, once found.

    Only a non-empty result is cached. ``resolve_head_revisions`` returns ``()``
    when ``alembic.ini`` is not found, which is what happens under a test that
    points ``SM_PROJECT_ROOT`` at a tmp dir; caching that would leave every
    later test in the worker unstamped while its app, resolving the real ini,
    demands the heads ("Database is N revision(s) behind").

    Plural: each module's first migration sets its own ``branch_labels``, so
    the history has one head per module and a real upgraded database carries
    an ``alembic_version`` row for each. Stamping only one leaves the rest
    looking un-applied, which now reads as a behind-head schema and puts every
    test app behind the setup gate.
    """
    global _heads_cache
    from simple_module_hosting.boot.migrations import resolve_head_revisions

    if _heads_cache is None:
        heads = resolve_head_revisions()
        if not heads:
            return heads
        _heads_cache = heads
    return _heads_cache


def _sync_create_all_with_metadata_events(sync_conn, bases, tables) -> None:
    """Create tables in global FK order while keeping each base's metadata events & sequences."""
    from sqlalchemy import MetaData
    from sqlalchemy.sql.ddl import SchemaGenerator, sort_tables_and_constraints

    class _MultiBaseSchemaGenerator(SchemaGenerator):
        def visit_metadata(self, metadata) -> None:
            target_tables = (
                self.tables if self.tables is not None else list(metadata.tables.values())
            )
            collection = sort_tables_and_constraints(
                [table for table in target_tables if self._can_create_table(table)]
            )
            creatable = {table for table, _fkcs in collection if table is not None}
            seen_seqs: set[int] = set()
            with ExitStack() as stack:
                for base in bases:
                    base_tables = [
                        table for table in base.metadata.tables.values() if table in creatable
                    ]
                    stack.enter_context(
                        self.with_ddl_events(
                            base.metadata, tables=base_tables, checkfirst=self.checkfirst
                        )
                    )
                for base in bases:
                    for seq in base.metadata._sequences.values():
                        if (
                            seq.column is None
                            and id(seq) not in seen_seqs
                            and self._can_create_sequence(seq)
                        ):
                            seen_seqs.add(id(seq))
                            self.traverse_single(seq, create_ok=True)
                for table, fkcs in collection:
                    if table is not None:
                        self.traverse_single(
                            table,
                            create_ok=True,
                            include_foreign_key_constraints=fkcs,
                            _is_metadata_operation=True,
                        )
                    else:
                        for fkc in fkcs:
                            self.traverse_single(fkc)

    sync_conn._run_ddl_visitor(
        _MultiBaseSchemaGenerator, MetaData(), checkfirst=True, tables=tables
    )


async def _create_all_tables(engine) -> None:
    """Create all module tables in a single connection.

    Also stamps the alembic_version table at heads so the app's startup
    migration check (``check_migrations``) treats the test DB as current.
    Without the stamp the check would raise because ``create_all`` doesn't
    touch alembic_version.
    """
    from sqlalchemy import text

    from simple_module_test.db.database import prepare_schema_once

    _ensure_models_imported()
    resolve_foreign_keys_if_changed(_fk_resolution_state)
    heads = _alembic_heads()
    bases = list(all_module_bases)
    tables = [table for base in bases for table in base.metadata.tables.values()]

    async def _build(engine) -> None:
        async with engine.begin() as conn:

            def _sync_create_all(sync_conn):
                _sync_create_all_with_metadata_events(sync_conn, bases, tables)

            await conn.run_sync(_sync_create_all)
            # Part of the build, so a reused Postgres schema's fingerprint covers it.
            # Created even with no heads to stamp: the build is copied into later
            # SQLite databases (``_sqlite_template``), and one that resolved no heads
            # must not hand a schema without the table to a test that stamps it.
            await conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS alembic_version "
                    "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
                )
            )

    # Postgres reuses the schema built for an earlier test, emptied of rows.
    await prepare_schema_once(engine, tables, _build)

    async with engine.begin() as conn:
        if heads:
            await conn.execute(text("DELETE FROM alembic_version"))
            for head in heads:
                await conn.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:v)"),
                    {"v": head},
                )
