"""``smpy doctor`` — run module diagnostics with optional ``--json`` output."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from simple_module_cli.commands._json_output import (
    emit_json,
    redirect_stdout_to_stderr,
    scrub_text,
)
from simple_module_cli.sources._project_cli_check import app_framework_pin, running_cli


def _missing_core_message() -> str:
    if app_framework_pin(Path.cwd()) is None:
        return "smpy doctor needs simple_module_core; run it inside a project."
    # Inside an app, this is a global smpy outside the app's venv (GH #929).
    return (
        f"this smpy ({running_cli()}) is not installed in this project's venv, "
        "so it cannot see the app's modules. Run `uv sync --all-packages`, "
        "then `uv run smpy doctor`."
    )


def _error_payload(message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "modules_checked": 0,
        "summary": {"errors": 1, "warnings": 0, "info": 0},
        "diagnostics": [],
        "error": scrub_text(message),
    }


def _serialize_diagnostic(finding: Any) -> dict[str, Any]:
    return {
        "code": str(finding.code),
        "level": str(finding.level.value),
        "module": scrub_text(str(finding.module_name)),
        "message": scrub_text(str(finding.message)),
        "file": scrub_text(str(finding.file)) if finding.file is not None else None,
        "suggestion": (
            scrub_text(str(finding.suggestion)) if finding.suggestion is not None else None
        ),
    }


def doctor_command(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON to stdout."),
    ] = False,
) -> None:
    """Check installed modules and their database compatibility."""
    try:
        from simple_module_core.__main__ import main as run_doctor
        from simple_module_core.__main__ import run_doctor_checks
        from simple_module_core.diagnostics import DiagnosticLevel
    except ImportError:
        message = _missing_core_message()
        if json_output:
            emit_json(_error_payload(message))
        else:
            typer.echo(f"ERROR: {message}", err=True)
        raise typer.Exit(1) from None

    if not json_output:
        raise typer.Exit(run_doctor())

    try:
        with redirect_stdout_to_stderr():
            modules_checked, diagnostics = run_doctor_checks()
    except Exception as exc:
        emit_json(_error_payload(str(exc)))
        raise typer.Exit(1) from None

    errors = sum(1 for d in diagnostics if d.level == DiagnosticLevel.ERROR)
    warnings = sum(1 for d in diagnostics if d.level == DiagnosticLevel.WARNING)
    info = sum(1 for d in diagnostics if d.level == DiagnosticLevel.INFO)
    emit_json(
        {
            "ok": errors == 0,
            "modules_checked": modules_checked,
            "summary": {"errors": errors, "warnings": warnings, "info": info},
            "diagnostics": [_serialize_diagnostic(d) for d in diagnostics],
            "error": None,
        }
    )
    raise typer.Exit(1 if errors else 0)
