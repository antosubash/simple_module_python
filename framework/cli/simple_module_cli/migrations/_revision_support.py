"""Pre-flight checks and helpers shared by ``smpy migrations new`` and ``autogenerate``."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, NoReturn

import typer

from simple_module_cli.migrations._status import collect_migration_status


def fail(message: str) -> NoReturn:
    """Print one plain error line and exit 1 (no usage block, no ``Invalid value``)."""
    typer.echo(f"ERROR: {message}", err=True)
    raise typer.Exit(1)


def alembic_missing(command_line: str) -> NoReturn:
    """Alembic is not importable: this is not the project's environment."""
    fail(
        "Alembic is not importable in this Python environment, so this is not the app's "
        f"venv. Run it from the app root with `uv run smpy {command_line}`."
    )


def database_behind_message(ini: Path) -> str | None:
    """What to run when the database has not applied every head, else ``None``.

    Alembic refuses to autogenerate against a database that is behind
    (``Target database is not up to date``); say the next step instead. Any
    failure to read the status is left for Alembic to report.
    """
    try:
        code, payload = collect_migration_status(config=ini)
    except Exception:
        return None
    if code != 0 or payload.get("up_to_date") is not False:
        return None
    pending = len(payload["pending_heads"])
    if not pending:
        # Every head is applied, but the database also lists revisions the scripts
        # do not have as heads. `make migrate` cannot fix that.
        return (
            f"The database's migration state ({payload.get('status', 'diverged')}) does not "
            "match the migration scripts, and Alembic will not autogenerate until it does. "
            "Run `uv run smpy migrations status` to see which revisions differ."
        )
    return (
        f"The database is behind the migrations ({pending} head(s) not applied), and Alembic "
        "will not autogenerate until it is current. Run `make migrate` "
        f"(or `uv run alembic -c {ini} upgrade heads`), then retry."
    )


def version_files(script: Any) -> set[Path]:
    """Every revision source file Alembic scans for ``script``."""
    return {
        path.resolve()
        for location in script._version_locations
        for path in Path(location).glob("*.py")
        if path.name != "__init__.py"
    }


def is_empty_revision(path: Path) -> bool:
    """True when both ``upgrade`` and ``downgrade`` only ``pass``."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return False
    bodies = {
        node.name: node.body
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in ("upgrade", "downgrade")
    }
    return len(bodies) == 2 and all(
        all(isinstance(stmt, ast.Pass) or _is_docstring(stmt) for stmt in body)
        for body in bodies.values()
    )


def _is_docstring(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _ancestors(script: Any, revision: str) -> set[str]:
    """Every revision that runs before ``revision``, by lineage or by ``depends_on``."""
    seen: set[str] = set()
    todo = [revision]
    while todo:
        rev = script.get_revision(todo.pop())
        for link in (rev.down_revision, rev.dependencies):
            if link:
                todo.extend(r.revision for r in script.get_revisions(link))
        todo = [name for name in todo if name not in seen]
        seen.update(todo)
    return seen


def _leading_heads(script: Any) -> list[str]:
    """The heads no other revision depends on: together they imply every revision."""
    return sorted(rev.revision for rev in script.get_revisions("heads"))


def pick_unscoped_head(script: Any) -> str | None:
    """Head to hang a framework-wide revision on; ``""`` needs no ``--head``.

    A single head needs none. With several (every app that owns a module has
    at least two) the host's ``initial`` branch is used, unless another head
    already depends on it. ``None`` means the caller must pass ``--head``.
    """
    if len(script.get_heads()) <= 1:
        return ""
    leading = _leading_heads(script)
    if len(leading) == 1:
        return leading[0]
    labels = {name for rev in script.walk_revisions() for name in rev.branch_labels}
    if "initial" not in labels:
        return None
    return "initial@head" if script.get_revision("initial@head").revision in leading else leading[0]


def other_heads(script: Any, chosen: str) -> list[str]:
    """The heads a new revision on ``chosen`` must depend on.

    The revision may alter a table that another branch creates. Without the
    dependency, ``upgrade heads`` on an empty database can run it first. Heads
    that others imply are left out, and so are heads that depend on ``chosen``:
    Alembic fails with a ``KeyError`` when a revision names both.
    """
    base = script.get_revision(chosen)
    if base is None:  # `--head base` starts a new branch
        return _leading_heads(script)
    return [
        head
        for head in _leading_heads(script)
        if head != base.revision and base.revision not in _ancestors(script, head)
    ]
