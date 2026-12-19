"""Helpers for Alembic integration with module-based metadata.

A host's ``migrations/env.py`` should call :func:`build_module_metadata` to
obtain the combined ``target_metadata`` for autogenerate, and
:func:`make_include_object` to obtain an ``include_object`` filter that
protects non-module tables from being touched by autogenerate.

This abstraction decouples the host from the import mechanics and is the
single place where a pip-installed module's ``<pkg>.models`` submodule gets
loaded — so every host scaffolded by ``smpy create-host`` behaves identically
whether the module was installed via workspace path, PyPI wheel, or
``pip install -e``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from typing import Any, Literal

from alembic.operations.ops import CreateIndexOp, CreateTableOp, DropIndexOp, DropTableOp
from simple_module_core import ModuleBase
from simple_module_core.diagnostics._expression_index import index_is_expression_based
from simple_module_core.modules.discovery import discover_modules, get_module_package_name
from sqlalchemy import Index, MetaData
from sqlalchemy.exc import NoReferenceError
from sqlalchemy.schema import SchemaItem

from simple_module_db.models.extensions import (  # noqa: F401  (ensure_db_extensions re-exported)
    ensure_db_extensions,
)
from simple_module_db.schema._metadata import (
    import_module_models,
    merge_module_metadata,
)
from simple_module_db.schema._migration_render import render_item  # noqa: F401  (re-exported)
from simple_module_db.schema._sqlite_index_compare import differs_only_in_sqlite_ordering
from simple_module_db.schema.migration_portability import (
    iter_ops_recursive,
    rewrite_boolean_defaults,
    silence_expression_index_reflection_warnings,
    sqlite_index_names,
    warn_unverifiable_expression_indexes,
)

logger = logging.getLogger(__name__)

# Matches alembic.context.configure's include_object signature exactly so
# type-checkers accept the returned filter without casts or ignores.
_SchemaItemType = (
    Literal["schema", "table", "column", "index", "unique_constraint", "foreign_key_constraint"]
    | Literal["check_constraint"]
)
IncludeObjectFn = Callable[[SchemaItem, str | None, _SchemaItemType, bool, SchemaItem | None], bool]
ProcessRevisionDirectivesFn = Callable[[object, object, list], None]


def build_module_metadata(modules: Sequence[ModuleBase] | None = None) -> MetaData:
    """Import every installed module's ``models`` submodule and return combined MetaData.

    Returns a single :class:`MetaData` containing every ``Table`` declared by
    every installed module's SQLAlchemy models. Modules without a ``models``
    submodule are skipped without error.

    :param modules: Optional list of already-discovered modules. When ``None``,
        :func:`discover_modules` is called to find them. Callers that already
        have the list (e.g. an env.py that shares state with the app) should
        pass it in to avoid re-parsing entry_points and re-running the
        framework version check.
    """
    if modules is None:
        modules = discover_modules()
    import_module_models(modules, get_package_name=get_module_package_name)
    return merge_module_metadata()


def _fk_signature(fk: Any) -> tuple[str, frozenset[tuple[str, str]]] | None:
    """Referred table and (local column, referred column) pairs of a foreign key."""
    try:
        elements = list(fk.elements)
        referred = elements[0].column.table.fullname
    except (AttributeError, IndexError, LookupError, NoReferenceError):
        return None  # unresolvable target: never treat it as a match
    return referred, frozenset((e.parent.name, e.column.name) for e in elements)


def _fk_replaced_in_model(metadata: MetaData, reflected_fk: SchemaItem) -> bool:
    """Whether the model declares the same foreign key with different options.

    A changed option (``ondelete``, ``deferrable``...) makes Alembic report the old
    constraint as removed and the new one as added. Hiding only the removal would
    leave the database with two foreign keys on the same columns. A key that differs
    in its columns or its target is a different constraint and stays preserved.
    """
    table = getattr(reflected_fk, "table", None)
    modeled = metadata.tables.get(table.fullname) if table is not None else None
    signature = _fk_signature(reflected_fk)
    if modeled is None or signature is None:
        return False
    return any(_fk_signature(fk) == signature for fk in modeled.foreign_key_constraints)


def _table_key(table: Any, fallback_name: str | None = None) -> str | None:
    """Return SQLAlchemy's schema-qualified table key (``schema.name`` or ``name``)."""
    key = getattr(table, "key", None)
    if isinstance(key, str):
        return key
    schema = getattr(table, "schema", None)
    name = getattr(table, "name", fallback_name)
    if name is None:
        return None
    return f"{schema}.{name}" if schema else name


def make_include_object(
    metadata: MetaData,
    *,
    ignore_unmodeled_fks: bool = True,
    allowed_tables: AbstractSet[str] | None = None,
) -> IncludeObjectFn:
    """Return an Alembic ``include_object`` filter scoped to the module tables.

    Call as ``context.configure(..., include_object=make_include_object(meta))``.
    The filter accepts only table keys present in ``metadata``, preventing
    autogenerate from diffing — and potentially dropping — tables that exist
    in the database but aren't owned by any installed module (e.g. a user
    table added by the host developer outside the module system).

    :param ignore_unmodeled_fks: When ``True`` (default), foreign-key
        constraints that exist in the live DB (reflected) but are absent from the
        SQLModel metadata are skipped instead of being emitted as ``op.drop_constraint``
        in the autogenerated migration. The framework's recommended pattern
        declares cross-module FKs at the migration level only (no Python-level
        relationship between modules), so those constraints look "unmodeled" to
        Alembic on every autogen run and would otherwise be silently dropped.
        Set to ``False`` to recover the prior, drop-on-sight behaviour.
    """
    allowlist = set(metadata.tables)
    if allowed_tables is not None:
        allowlist &= set(allowed_tables)

    def include_object(
        object: SchemaItem,
        name: str | None,
        type_: _SchemaItemType,
        reflected: bool,
        compare_to: SchemaItem | None,
    ) -> bool:
        if type_ == "table":
            return _table_key(object, name) in allowlist
        if type_ == "index" and differs_only_in_sqlite_ordering(object, compare_to):
            # SQLite reflects ``created_at DESC`` as a plain column (GH #869).
            return False
        if (
            ignore_unmodeled_fks
            and type_ == "foreign_key_constraint"
            and reflected
            and compare_to is None
            and not _fk_replaced_in_model(metadata, object)
        ):
            return False
        parent_table = getattr(object, "table", None)
        if parent_table is not None:
            return _table_key(parent_table) in allowlist
        return True

    return include_object


def make_process_revision_directives(
    metadata: MetaData,
) -> ProcessRevisionDirectivesFn:
    """Return an Alembic ``process_revision_directives`` hook that re-adds
    expression-based indexes silently dropped by autogenerate.

    SQLAlchemy 2.0 can't reflect expression-based indexes (functional indexes
    like ``CREATE INDEX ... ON t (lower(email))``) under the SQLite dialect.
    Autogenerate guards against false-positive diffs there by *skipping* the
    index entirely — which is correct for an "existing table, can't tell if
    the index already exists" diff, but disastrous on initial CREATE TABLE:
    SQLite dev DBs end up without an index that production Postgres has.

    This hook walks each generated ``MigrationScript`` and, for every
    ``CreateTableOp`` whose target table has expression-based indexes in the
    metadata, appends a matching ``CreateIndexOp``. The reverse ``DropIndexOp``
    is inserted into ``downgrade_ops`` before the table drop for symmetry —
    not strictly required (dropping the table drops the index) but it keeps
    autogen output readable.

    The injection is idempotent, and has to be: a dialect that *can* reflect
    expression-based indexes (PostgreSQL) already emits the index itself, so
    re-adding it unconditionally produced a migration with two identical
    ``create_index`` calls that failed on first run with ``DuplicateTable``.
    Any index already named in the op tree — at any nesting depth — is left
    alone, which keeps this dialect-agnostic rather than special-casing SQLite.

    It also rewrites ``0``/``1``/``false``/``true`` server defaults on Boolean
    columns to ``sa.false()``/``sa.true()`` and, when running on SQLite, names
    the expression indexes the revision misses (see
    :mod:`simple_module_db.schema.migration_portability`).

    Call as::

        context.configure(
            ...,
            process_revision_directives=make_process_revision_directives(target_metadata),
        )
    """
    silence_expression_index_reflection_warnings(metadata)
    expression_indexes: dict[tuple[str | None, str], list[Index]] = {}
    for table in metadata.tables.values():
        for index in table.indexes:
            if index_is_expression_based(index):
                expression_indexes.setdefault((table.schema, table.name), []).append(index)

    def process_revision_directives(context, revision, directives):
        dialect_name = getattr(getattr(context, "dialect", None), "name", None)
        for script in directives:
            upgrade_ops = getattr(script, "upgrade_ops", None)
            if upgrade_ops is not None:
                rewrite_boolean_defaults(upgrade_ops)
                if expression_indexes:
                    _inject_create_index_after_create_table(upgrade_ops, expression_indexes)
                # After the re-emission, so an index this revision creates is not reported.
                warn_unverifiable_expression_indexes(
                    dialect_name, metadata, upgrade_ops, _existing_sqlite_indexes(context)
                )
            downgrade_ops = getattr(script, "downgrade_ops", None)
            if downgrade_ops is not None:
                # A downgrade re-creates dropped tables/columns from reflected
                # state, so it carries the same ``sa.text('0')`` Boolean defaults.
                rewrite_boolean_defaults(downgrade_ops)
                if expression_indexes:
                    _inject_drop_index_before_drop_table(downgrade_ops, expression_indexes)

    return process_revision_directives


def _existing_sqlite_indexes(context) -> set[str]:
    connection = getattr(context, "connection", None)
    if connection is None or connection.dialect.name != "sqlite":
        return set()
    return sqlite_index_names(connection)


def _existing_index_names(container, op_type) -> set[tuple[str | None, str | None]]:
    """``(schema, index_name)`` of every ``op_type`` index op already under ``container``."""
    return {
        (getattr(op, "schema", None), getattr(op, "index_name", None))
        for op in iter_ops_recursive(container)
        if isinstance(op, op_type)
    }


def _inject_create_index_after_create_table(upgrade_ops, expression_indexes) -> None:
    existing_index_names = _existing_index_names(upgrade_ops, CreateIndexOp)
    new_ops: list = []
    for op in upgrade_ops.ops:
        new_ops.append(op)
        if not isinstance(op, CreateTableOp):
            continue
        for index in expression_indexes.get((op.schema, op.table_name), []):
            key = (op.schema, index.name)
            if key in existing_index_names:
                continue
            new_ops.append(CreateIndexOp.from_index(index))
            existing_index_names.add(key)
            logger.info(
                "Re-emitting expression-based index %r on %r — autogenerate "
                "skipped it (dialect can't reflect functional indexes).",
                index.name,
                op.table_name,
            )
    upgrade_ops.ops = new_ops


def _inject_drop_index_before_drop_table(downgrade_ops, expression_indexes) -> None:
    existing_drop_names = _existing_index_names(downgrade_ops, DropIndexOp)
    new_ops: list = []
    for op in downgrade_ops.ops:
        if isinstance(op, DropTableOp):
            for index in expression_indexes.get((op.schema, op.table_name), []):
                key = (op.schema, index.name)
                if key in existing_drop_names:
                    continue
                new_ops.append(DropIndexOp(index.name, table_name=op.table_name, schema=op.schema))
                existing_drop_names.add(key)
        new_ops.append(op)
    downgrade_ops.ops = new_ops
