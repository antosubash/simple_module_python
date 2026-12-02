"""``smpy schedule`` — inspect and execute registered periodic jobs (GH #1349).

``simple_module_hosting`` is imported lazily inside command bodies so the
standalone ``simple_module_cli`` package stays free of framework dependencies
(``test_no_framework_deps``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

schedule_app = typer.Typer(help="Inspect and run scheduled jobs.", no_args_is_help=True)

_AppOption = Annotated[
    str | None,
    typer.Option(
        "--app",
        help="Import path 'module:factory' (or 'module:app') for a custom host app.",
    ),
]


def _configure_stderr_logging() -> None:
    """Route Python logging to stderr so stdout stays machine-readable."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            if isinstance(handler, logging.StreamHandler) and handler.stream is sys.stdout:
                handler.stream = sys.stderr


def _project_root(*, set_env: bool = True) -> Path:
    root = Path(os.environ.get("SM_PROJECT_ROOT") or Path.cwd())
    if set_env:
        os.environ.setdefault("SM_PROJECT_ROOT", str(root))
    return root


def _build_app(project_root: Path, *, offline: bool) -> Any:
    try:
        from simple_module_core.settings.dotenv import load_dotenv_into_environ
        from simple_module_hosting import create_app, merge_host_settings
    except ImportError:
        typer.echo(
            "error: simple_module_hosting is not installed — run this from a host "
            "project (`uv run smpy schedule ...`).",
            err=True,
        )
        raise typer.Exit(code=1) from None

    def warn(reason: str) -> None:
        typer.echo(f"warning: {reason}", err=True)

    load_dotenv_into_environ(project_root / ".env")
    settings = merge_host_settings(strict=not offline, warn_unavailable=warn)
    settings.in_process_scheduler = False
    return create_app(settings)


def _load_app(app_spec: str | None, *, offline: bool) -> Any:
    project_root = _project_root(set_env=not app_spec)
    if app_spec is None:
        return _build_app(project_root, offline=offline)
    from simple_module_cli.commands.openapi_cmd import _load_app_from_spec

    app = _load_app_from_spec(app_spec, project_root)
    if hasattr(getattr(app, "state", None), "sm"):
        app.state.sm.settings.in_process_scheduler = False
    return app


def _serialize_job(job: Any) -> dict[str, Any]:
    """Allowlisted JSON projection of a ScheduledJob."""
    return {
        "name": job.name,
        "module": job.module,
        "scope": job.scope,
        "interval_seconds": job.interval_seconds,
        "ttl": job.ttl,
        "timeout": job.timeout,
        "run_on_shutdown": job.run_on_shutdown,
        "jitter_fraction": job.jitter_fraction,
        "description": job.description,
    }


@schedule_app.command("list")
def list_schedules(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit registered schedules as JSON on stdout."),
    ] = False,
    app_factory: _AppOption = None,
) -> None:
    """List every scheduled job registered by the host and its modules."""
    _configure_stderr_logging()
    host_app = _load_app(app_factory, offline=True)
    jobs = host_app.state.sm.schedules.all()
    if json_output:
        typer.echo(json.dumps([_serialize_job(job) for job in jobs], indent=2))
        return
    if not jobs:
        typer.echo("No scheduled jobs registered.")
        return
    for job in jobs:
        owner = f" ({job.module})" if job.module else ""
        typer.echo(
            f"{job.name}{owner}  scope={job.scope}  interval={job.interval_seconds}s  "
            f"timeout={job.timeout}s  ttl={job.ttl}s"
        )


async def _execute_one_shot(host_app: Any, job_name: str | None) -> list[Any]:
    from simple_module_hosting.scheduling.runner import run_due_schedules

    async with host_app.router.lifespan_context(host_app):
        return await run_due_schedules(host_app, job_name=job_name)


@schedule_app.command("run")
def run_schedules(
    job: Annotated[
        str | None,
        typer.Option("--job", help="Run only the named scheduled job."),
    ] = None,
    app_factory: _AppOption = None,
) -> None:
    """Run due scheduled jobs (or a single ``--job``) and exit."""
    _configure_stderr_logging()
    host_app = _load_app(app_factory, offline=False)
    if job is not None and host_app.state.sm.schedules.get(job) is None:
        typer.echo(f"error: unknown scheduled job {job!r}", err=True)
        raise typer.Exit(code=1)

    results = asyncio.run(_execute_one_shot(host_app, job))
    if not results:
        typer.echo("No scheduled jobs were due.")
        return

    had_failure = False
    for res in results:
        detail = f" ({res.error})" if res.error else ""
        typer.echo(f"{res.name}: {res.status}{detail}")
        if res.status in ("failed", "timed_out"):
            had_failure = True

    if had_failure:
        raise typer.Exit(code=1)
