"""``smpy schedule`` — inspect and execute registered periodic jobs (GH #1349).

``simple_module_hosting`` is imported lazily inside command bodies so the
standalone ``simple_module_cli`` package stays free of framework dependencies
(``test_no_framework_deps``).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Annotated, Any

import typer

from simple_module_cli.commands._json_output import (
    emit_json,
    redirect_stdout_to_stderr,
    scrub_text,
)

schedule_app = typer.Typer(help="Inspect and run scheduled jobs.", no_args_is_help=True)

_AppOption = Annotated[
    str | None,
    typer.Option(
        "--app",
        help="Import path 'module:factory' (or 'module:app') for a custom host app.",
    ),
]


def _project_root(*, set_env: bool = True) -> Path:
    root = Path(os.environ.get("SM_PROJECT_ROOT") or Path.cwd())
    if set_env:
        os.environ.setdefault("SM_PROJECT_ROOT", str(root))
    return root


def _build_app(project_root: Path, *, offline: bool) -> Any:
    try:
        from simple_module_core.settings.dotenv import load_dotenv_into_environ
        from simple_module_hosting import create_app, merge_host_settings
        from simple_module_hosting.boot.host import _offline_settings
    except ImportError as exc:
        raise RuntimeError(
            "simple_module_hosting is not installed — run this from a host "
            "project (`uv run smpy schedule ...`)."
        ) from exc

    def warn(reason: str) -> None:
        typer.echo(f"warning: {reason}", err=True)

    load_dotenv_into_environ(project_root / ".env")
    if offline:
        settings = _offline_settings()
        settings.in_process_scheduler = False
        return create_app(settings)
    settings = merge_host_settings(strict=True, warn_unavailable=warn)
    settings.in_process_scheduler = False
    return create_app(settings)


def _load_app(app_spec: str | None, *, offline: bool) -> Any:
    project_root = _project_root(set_env=not app_spec)
    if app_spec is None:
        return _build_app(project_root, offline=offline)
    from simple_module_cli.commands.openapi_cmd import load_app_from_spec

    app = load_app_from_spec(app_spec, project_root, offline=offline)
    if hasattr(getattr(app, "state", None), "sm"):
        app.state.sm.settings.in_process_scheduler = False
    return app


def _serialize_job(job: Any) -> dict[str, Any]:
    """Allowlisted JSON projection of a ScheduledJob."""
    return {
        "name": scrub_text(str(job.name)),
        "module": scrub_text(str(job.module)) if job.module is not None else None,
        "scope": scrub_text(str(job.scope)),
        "interval_seconds": job.interval_seconds,
        "ttl": job.ttl,
        "timeout": job.timeout,
        "run_on_shutdown": bool(job.run_on_shutdown),
        "jitter_fraction": job.jitter_fraction,
        "description": scrub_text(str(job.description)),
    }


def _schedule_list_error(message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "count": 0,
        "schedules": [],
        "error": scrub_text(message),
    }


def _collect_schedule_list(app_factory: str | None) -> tuple[int, dict[str, Any]]:
    try:
        host_app = _load_app(app_factory, offline=True)
        jobs = host_app.state.sm.schedules.all()
        items = [_serialize_job(job) for job in jobs]
    except Exception as exc:
        return 1, _schedule_list_error(str(exc))
    return 0, {
        "ok": True,
        "count": len(items),
        "schedules": items,
        "error": None,
    }


@schedule_app.command("list")
def list_schedules(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit registered schedules as JSON on stdout."),
    ] = False,
    app_factory: _AppOption = None,
) -> None:
    """List every scheduled job registered by the host and its modules (offline inspection)."""
    if json_output:
        with redirect_stdout_to_stderr():
            code, payload = _collect_schedule_list(app_factory)
        emit_json(payload)
        raise typer.Exit(code)

    code, payload = _collect_schedule_list(app_factory)
    if code != 0:
        typer.echo(f"error: {payload['error']}", err=True)
        raise typer.Exit(code)
    items = payload["schedules"]
    if not items:
        typer.echo("No scheduled jobs registered.")
        return
    for item in items:
        owner = f" ({item['module']})" if item["module"] else ""
        typer.echo(
            f"{item['name']}{owner}  scope={item['scope']}  interval={item['interval_seconds']}s  "
            f"timeout={item['timeout']}s  ttl={item['ttl']}s"
        )


async def _execute_one_shot(host_app: Any, job_name: str | None) -> list[Any]:
    from simple_module_hosting.scheduling.runner import run_due_schedules

    async with host_app.router.lifespan_context(host_app):
        migration = getattr(host_app.state, "migration", None)
        if (
            getattr(host_app.state, "deferred_data_compatibility", None)
            or getattr(host_app.state, "deferred_startup", None)
            or (isinstance(migration, dict) and migration.get("is_current") is False)
        ):
            raise RuntimeError(
                "first-run database migrations or module startup are still pending; "
                "complete setup before running scheduled jobs."
            )
        return await run_due_schedules(host_app, job_name=job_name)


@schedule_app.command("run")
def run_schedules(
    job: Annotated[
        str | None,
        typer.Option("--job", help="Run only the named scheduled job."),
    ] = None,
    app_factory: _AppOption = None,
) -> None:
    """Run all registered jobs (or a single ``--job``) once and exit.

    External schedulers (Kubernetes CronJob, systemd timers, cron) manage
    cadence; pass ``--job NAME`` per trigger when jobs have different intervals.
    """
    try:
        host_app = _load_app(app_factory, offline=False)
    except Exception as exc:
        typer.echo(f"error: {scrub_text(str(exc))}", err=True)
        raise typer.Exit(code=1) from None
    if job is not None and host_app.state.sm.schedules.get(job) is None:
        typer.echo(f"error: unknown scheduled job {job!r}", err=True)
        raise typer.Exit(code=1)

    try:
        results = asyncio.run(_execute_one_shot(host_app, job))
    except RuntimeError as exc:
        typer.echo(f"error: {scrub_text(str(exc))}", err=True)
        raise typer.Exit(code=1) from None
    if not results:
        typer.echo("No scheduled jobs registered.")
        return

    had_failure = False
    for res in results:
        detail = f" ({res.error})" if res.error else ""
        typer.echo(f"{res.name}: {res.status}{detail}")
        if res.status in ("failed", "timed_out", "skipped_lease_error"):
            had_failure = True

    if had_failure:
        raise typer.Exit(code=1)
