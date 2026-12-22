"""SM039: a model column or table changed with no revision (doctor only).

SM010 compares revision heads and SM011 table names; neither sees a new column,
so the first query against it is a bare 500. This runs the comparison
``alembic check`` makes and names the module to autogenerate a revision for.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from simple_module_core.diagnostics._expression_index import module_all_tables
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel
from simple_module_core.modules._module_conventions import to_snake_case

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

SCHEMA_DRIFT_CODE = "SM039"
_SHOWN = 3


def _owner_of(table: str, modules: Iterable[ModuleBase]) -> str | None:
    """The module label whose models declare *table* (else the one its name prefixes)."""
    labels = []
    for mod in modules:
        label = to_snake_case(mod.meta.name)
        if any(t.name == table for t in module_all_tables(mod)):
            return label
        labels.append(label)
    owners = [label for label in labels if table.startswith(f"{label}_")]
    return max(owners, key=len, default=None)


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
                module_name="migrations",
                suggestion="Run `uv run alembic -c <alembic.ini> check` to see the error.",
            )
        ]
    # SM011 already names a table no revision creates.
    differences = [
        d
        for d in differences
        if not (d.operation == "add_table" and d.table in reported_missing_tables)
    ]
    by_module: dict[str, list[str]] = {}
    for diff in differences:
        by_module.setdefault(_owner_of(diff.table, modules) or "<module>", []).append(str(diff))
    found: list[Diagnostic] = []
    for label, items in sorted(by_module.items()):
        extra = len(items) - _SHOWN
        listed = ", ".join(items[:_SHOWN]) + (f" and {extra} more" if extra > 0 else "")
        found.append(
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code=SCHEMA_DRIFT_CODE,
                message=(
                    f"The models differ from the database at head, so no revision covers "
                    f"them: {listed}"
                ),
                module_name=label if label != "<module>" else "migrations",
                suggestion=(
                    f'Run: smpy migrations new {label} -m "describe the change", review the '
                    "revision, then `make migrate`"
                ),
            )
        )
    return found
