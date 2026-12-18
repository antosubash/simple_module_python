"""Public Alembic environment runner shared by generated and in-tree hosts."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from logging.config import fileConfig
from pathlib import Path

from simple_module_core import ModuleBase
from simple_module_core.modules.discovery import (
    SM_MIGRATION_TARGET_MODULE_ENV,
    discover_modules,
    get_module_package_name,
    to_snake_case,
)
from simple_module_db import (
    build_module_metadata,
    detect_provider,
    ensure_db_extensions,
    make_include_object,
    make_process_revision_directives,
    render_item,
)
from simple_module_db.schema.migrations import IncludeObjectFn
from sqlalchemy import MetaData, engine_from_config, pool
from sqlalchemy.engine import make_url

from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

logger = logging.getLogger("alembic.env")


def _scoped_table_names(
    target_label: str,
    target_metadata: MetaData,
    modules: Sequence[ModuleBase],
) -> set[str] | None:
    """Return table names owned by ``target_label`` when a matching module has tables."""
    from simple_module_db.models.base import all_module_bases

    matching_base_names: set[str] = set()
    for mod in modules:
        pkg = get_module_package_name(mod)
        pkg_label = pkg.replace(".", "_")
        meta_label = to_snake_case(mod.meta.name)
        if target_label in {pkg, pkg_label, meta_label}:
            matching_base_names.update({target_label, pkg, pkg_label, meta_label})
    if not matching_base_names:
        return None
    table_names = {
        table.name
        for base in all_module_bases
        if getattr(base, "__module_name__", None) in matching_base_names
        for table in base.metadata.tables.values()
    } & set(target_metadata.tables)
    return table_names or None


def _scoped_include_object(
    base_include_object: IncludeObjectFn,
    scoped_tables: set[str],
) -> IncludeObjectFn:
    def include_object(object, name, type_, reflected, compare_to):
        if type_ == "table":
            return name in scoped_tables and base_include_object(
                object, name, type_, reflected, compare_to
            )
        parent_table = getattr(object, "table", None)
        if parent_table is not None and parent_table.name not in scoped_tables:
            return False
        return base_include_object(object, name, type_, reflected, compare_to)

    return include_object


def run_migrations(context) -> None:
    """Run an Alembic environment with metadata from every installed module.

    Pass ``alembic.context`` from env.py. The setup wizard's locked URL wins
    over Settings; CLI settings resolve dotenv and anchor relative SQLite URLs.
    Both modes install the shared include/render/revision hooks. Online runs
    commit module extensions before revisions and dispose their sync engine.
    """
    from simple_module_hosting.config.settings import Settings

    config = context.config
    if config.config_file_name is not None:
        # The setup wizard runs in-process; keep existing app loggers enabled.
        fileConfig(config.config_file_name, disable_existing_loggers=False)

    modules = discover_modules()
    target_metadata = build_module_metadata(modules)
    base_include_object = make_include_object(target_metadata)
    target_label = os.environ.get(SM_MIGRATION_TARGET_MODULE_ENV, "").strip()
    scoped_tables = (
        _scoped_table_names(target_label, target_metadata, modules) if target_label else None
    )
    include_object = (
        _scoped_include_object(base_include_object, scoped_tables)
        if scoped_tables is not None
        else base_include_object
    )
    # Preserve expression indexes, portable Boolean defaults and SQLite warnings.
    process_revision_directives = make_process_revision_directives(target_metadata)

    def _get_url() -> str:
        """Read database URL from settings, convert async to sync driver.

        The resolved URL is logged so the target is never a guess. ``.env``
        discovery walks up from the cwd and relative sqlite paths are anchored to
        the project root, so a wrong cwd no longer silently redirects the schema —
        but migrating the wrong database is quiet enough when it does happen
        (a stray app.db, nothing else) that printing the target, password masked,
        is worth the one line.
        """
        database_url = (
            config.attributes.get(ALEMBIC_DATABASE_URL_ATTRIBUTE) or Settings().database_url
        )
        detect_provider(database_url)
        url = database_url.replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")
        logger.info(
            "Migrating %s (cwd=%s)", make_url(url).render_as_string(hide_password=True), Path.cwd()
        )
        return url

    def run_migrations_offline() -> None:
        """Run migrations in 'offline' mode — generates SQL without a live DB."""
        url = _get_url()
        context.configure(
            url=url,
            target_metadata=target_metadata,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            include_object=include_object,
            render_item=render_item,
            process_revision_directives=process_revision_directives,
        )

        # Emit CREATE EXTENSION for what modules declare (ModuleBase.db_extensions).
        ensure_db_extensions(None, modules)
        with context.begin_transaction():
            context.run_migrations()

    def run_migrations_online() -> None:
        """Run migrations against a live database."""
        configuration = config.get_section(config.config_ini_section, {})
        configuration["sqlalchemy.url"] = _get_url()

        connectable = engine_from_config(
            configuration,
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )

        try:
            with connectable.connect() as connection:
                context.configure(
                    connection=connection,
                    target_metadata=target_metadata,
                    include_object=include_object,
                    render_item=render_item,
                    process_revision_directives=process_revision_directives,
                )

                # Extensions first, in their own committed transaction, so revisions
                # that use their types find them installed (ModuleBase.db_extensions).
                ensure_db_extensions(connection, modules)
                connection.commit()

                with context.begin_transaction():
                    context.run_migrations()
        finally:
            connectable.dispose()

    if context.is_offline_mode():
        run_migrations_offline()
    else:
        run_migrations_online()
