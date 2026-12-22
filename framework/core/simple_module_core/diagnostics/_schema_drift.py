"""SM039: a model column or table changed with no revision (doctor only).

SM010 compares revision heads and SM011 table names; neither sees a new column,
so the first query against it is a bare 500. This runs the comparison
``alembic check`` makes and names the module to autogenerate a revision for.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from simple_module_core.diagnostics._migration import MIGRATION_OWNER, module_table_owners
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel, first_few
from simple_module_core.modules._module_conventions import to_snake_case

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

SCHEMA_DRIFT_CODE = "SM039"


def _label_by_prefix(table: str, modules: Iterable[ModuleBase]) -> str:
    """The module a table no model declares belongs to, by its ``<module>_`` prefix."""
    labels = (to_snake_case(mod.meta.name) for mod in modules)
    owners = [label for label in labels if table.startswith(f"{label}_")]
    return max(owners, key=len, default="<module>")


def schema_drift_diagnostics(
    modules: Collection[ModuleBase],
    database_url: str,
    alembic_ini: str | Path,
    *,
    reported_missing_tables: Collection[str] = (),
) -> list[Diagnostic]:
    """SM039 (WARNING) per module whose models differ from a database at head."""
    from simple_module_db.schema.drift import schema_drift

    try:
        differences = schema_drift(database_url, alembic_ini)
    except Exception as exc:
        # The message can carry credentials: name the class only.
        return [
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code=SCHEMA_DRIFT_CODE,
                message=(
                    f"Could not compare the models with the database ({type(exc).__name__}); "
                    "column drift was not checked"
                ),
                module_name=MIGRATION_OWNER,
                suggestion=(
                    "Run `uv run alembic -c <alembic.ini> check` to see the error. If a module "
                    "needs a database extension that is not installed, run `make migrate` first"
                ),
            )
        ]
    # SM011 already names a table no revision creates; its indexes come with it. SM011
    # does not look inside named schemas, so trust it only where Alembic agrees.
    new_tables = {d.table for d in differences if d.operation == "add_table"}
    skipped = new_tables.intersection(reported_missing_tables)
    differences = [d for d in differences if d.table not in skipped]
    owners = module_table_owners(modules)
    by_module: dict[str, list[str]] = {}
    for diff in differences:
        label = owners.get(diff.table) or _label_by_prefix(diff.table, modules)
        by_module.setdefault(label, []).append(str(diff))
    found: list[Diagnostic] = []
    for label, items in sorted(by_module.items()):
        found.append(
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code=SCHEMA_DRIFT_CODE,
                message=(
                    f"The models differ from the database at head, so no revision covers "
                    f"them: {first_few(items)}"
                ),
                module_name=label if label != "<module>" else MIGRATION_OWNER,
                suggestion=(
                    f'Run: smpy migrations new {label} -m "describe the change", review the '
                    "revision, then `make migrate`"
                ),
            )
        )
    return found
