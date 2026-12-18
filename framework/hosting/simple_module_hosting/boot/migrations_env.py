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
    module_package_labels,
    resolve_target_module,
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
from sqlalchemy import MetaData, engine_from_config, pool
from sqlalchemy.engine import make_url

from simple_module_hosting.boot.migrations import ALEMBIC_DATABASE_URL_ATTRIBUTE

logger = logging.getLogger("alembic.env")


def _tables_for_names(
    bases: Sequence,
    names: set[str],
    target_tables: set[str],
) -> set[str]:
    return {
        table.name
        for base in bases
        if getattr(base, "__module_name__", None) in names
        for table in base.metadata.tables.values()
    } & target_tables


def _scoped_table_names(
    target_label: str,
    target_metadata: MetaData,
    modules: Sequence[ModuleBase],
) -> set[str] | None:
    """Return table names owned by ``target_label`` when a matching module has tables."""
    from simple_module_db.models.base import all_module_bases

    mod = resolve_target_module(target_label, modules)
    if mod is None:
        return None
    target_tables = {table.name for table in target_metadata.tables.values()}
    pkg = get_module_package_name(mod)
    table_names = _tables_for_names(all_module_bases, {pkg}, target_tables)
    if table_names:
        return table_names

    other_pkg_labels = {
        other_label
        for other in modules
        if other is not mod
        for other_label in module_package_labels(other)[1]
    }
    other_meta_labels = {to_snake_case(other.meta.name) for other in modules if other is not mod}
    tiers = (
        (pkg.replace(".", "_"), other_pkg_labels),
        (to_snake_case(mod.meta.name), other_pkg_labels | other_meta_labels),
    )
    collision: str | None = None
    for alias, owned_by_other in tiers:
        table_names = _tables_for_names(all_module_bases, {alias}, target_tables)
        if alias in owned_by_other:
            if table_names and collision is None:
                collision = alias
            continue
        if table_names:
            return table_names
    if collision is not None:
        raise ValueError(
            f"Ambiguous migration table ownership for {target_label!r}: "
            f"alias {collision!r} collides with another installed module"
        )
    return None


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

    target_label = os.environ.get(SM_MIGRATION_TARGET_MODULE_ENV, "").strip()
    modules = discover_modules(strict=True) if target_label else discover_modules()
    target_metadata = build_module_metadata(modules)
    scoped_tables = (
        _scoped_table_names(target_label, target_metadata, modules) if target_label else None
    )
    include_object = make_include_object(target_metadata, allowed_tables=scoped_tables)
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
