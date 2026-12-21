"""Alembic migration-state diagnostics (SM010, SM011)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Set
from typing import TYPE_CHECKING

from simple_module_core.diagnostics._expression_index import module_all_tables
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

MIGRATION_DRIFT_CODE = "SM010"
MIGRATION_OWNER = "migrations"
_SUGGEST_MIGRATE = "Run: make migrate"


def module_table_names(modules: Iterable[ModuleBase]) -> set[str]:
    """Names of the tables declared in each module's ``models`` (the set SM026 checks)."""
    return {table.name for mod in modules for table in module_all_tables(mod)}


def module_table_owners(modules: Iterable[ModuleBase]) -> dict[str, str]:
    """Table name -> the module label ``smpy migrations new`` takes for it."""
    from simple_module_core.modules._module_conventions import to_snake_case

    return {
        table.name: to_snake_case(mod.meta.name)
        for mod in modules
        for table in module_all_tables(mod)
    }


class MigrationDiagnostics:
    """Validates database migration state."""

    def check_heads(self, current: Set[str], heads: Set[str]) -> list[Diagnostic]:
        """SM010 for a database missing any head; the boot check's ``heads - current`` rule.

        A never-migrated database is a WARNING: a production boot sends it to
        ``/setup`` rather than refusing it. One behind on any branch is an ERROR,
        because a production boot refuses it.
        """
        missing = heads - current
        if not missing:
            return []
        if not current:
            return [
                Diagnostic(
                    level=DiagnosticLevel.WARNING,
                    code=MIGRATION_DRIFT_CODE,
                    message="Database has never been migrated (no alembic_version)",
                    module_name=MIGRATION_OWNER,
                    suggestion=_SUGGEST_MIGRATE,
                )
            ]
        return [
            Diagnostic(
                level=DiagnosticLevel.ERROR,
                code=MIGRATION_DRIFT_CODE,
                message=(
                    f"Database is behind: missing heads {', '.join(map(repr, sorted(missing)))}"
                ),
                module_name=MIGRATION_OWNER,
                suggestion=_SUGGEST_MIGRATE,
            )
        ]

    def check_revision_mismatch(
        self,
        current_revision: str | None,
        head_revision: str | None,
    ) -> list[Diagnostic]:
        """SM010: Error if database is not at the migration head."""
        if current_revision == head_revision:
            return []
        return [
            Diagnostic(
                level=DiagnosticLevel.ERROR,
                code=MIGRATION_DRIFT_CODE,
                message=(f"Database at revision {current_revision!r}, expected {head_revision!r}"),
                module_name=MIGRATION_OWNER,
                suggestion=_SUGGEST_MIGRATE,
            )
        ]

    def check_table_coverage(
        self,
        module_tables: set[str],
        migrated_tables: set[str],
        table_owners: Mapping[str, str] | None = None,
    ) -> list[Diagnostic]:
        """SM011: Warning for module tables a database at every head does not have."""
        missing = module_tables - migrated_tables
        owners = table_owners or {}
        return [
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code="SM011",
                message=(
                    f"Table '{table}' is declared in models but missing from the migrated "
                    "database, so no migration creates it"
                ),
                module_name=MIGRATION_OWNER,
                suggestion=(
                    f"Run: smpy migrations new {owners.get(table, '<module>')} "
                    f'-m "add {table}", then `make migrate`'
                ),
            )
            for table in sorted(missing)
        ]
