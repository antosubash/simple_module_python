"""Post-scaffold installation and migration helpers for ``smpy new``."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import typer

from simple_module_cli.migrations._migration_support import NO_ALEMBIC_CONFIG, resolve_alembic_ini

__all__ = [
    "alembic_argv",
    "bootstrap_initial_migration",
    "echo_next_steps",
    "run_post_scaffold_install",
]

_ALEMBIC = ("uv", "run", "alembic")


def alembic_argv(target: Path, host_dir: Path) -> list[str]:
    """Alembic argv to run **from the project root** (``target``)."""
    ini = resolve_alembic_ini(target)
    if ini is None:
        raise typer.BadParameter(NO_ALEMBIC_CONFIG)
    alembic = _ALEMBIC if host_dir == target else ("uv", "run", "--project", "host", "alembic")
    return [*alembic, "-c", str(ini.relative_to(target))]


def _run_quietly(
    cmd: list[str],
    cwd: Path,
    *,
    report: bool = True,
    run_proc: Callable[..., Any] = subprocess.run,
) -> bool:
    """Run a setup step, showing its output only when it fails (GH #917)."""
    try:
        result = run_proc(
            cmd, cwd=cwd, check=False, capture_output=True, text=True, errors="replace"
        )
    except OSError as exc:
        if report:
            typer.echo(
                f"WARNING: {' '.join(cmd)} could not run ({exc}); finish setup manually.", err=True
            )
        return False
    if result.returncode == 0:
        return True
    if not report:
        return False
    typer.echo(f"{result.stdout}{result.stderr}", err=True)
    typer.echo(
        f"WARNING: {' '.join(cmd)} failed (exit {result.returncode}); finish setup manually.",
        err=True,
    )
    return False


def _sync_retrying_with_refresh(
    cmd: list[str], cwd: Path, *, run_proc: Callable[..., Any] = subprocess.run
) -> bool:
    """``uv sync``, retried once with ``--refresh`` when it fails (GH #932)."""
    if _run_quietly(cmd, cwd, report=False, run_proc=run_proc):
        return True
    typer.echo("uv's cached PyPI index may predate this release; retrying with --refresh...")
    return _run_quietly([*cmd, "--refresh"], cwd, run_proc=run_proc)


def bootstrap_initial_migration(
    target: Path,
    host_dir: Path,
    alembic: list[str],
    *,
    run_proc: Callable[..., Any] = subprocess.run,
) -> bool:
    """Autogenerate the baseline migration if the scaffold ships none."""
    versions_dir = host_dir / "migrations" / "versions"
    if any(p.name != "__init__.py" for p in versions_dir.glob("*.py")):
        return True
    rev = [*alembic, "revision", "--autogenerate", "-m", "initial schema"]
    return _run_quietly([*rev, "--branch-label", "initial"], target, run_proc=run_proc)


def echo_next_steps(
    target: Path,
    setup: list[str],
    resolved: Sequence[str],
    *,
    cli_name: str | None = None,
    flat: bool = False,
) -> None:
    typer.echo("\nNext steps:")
    typer.echo(f"  cd {target}")
    for step in [*setup, "make dev"]:
        typer.echo(f"  {step}")
    typer.echo("  make docker-up   # or run the full stack in containers")
    if "background_tasks" in resolved:
        typer.echo("  docker compose up -d redis worker beat   # background jobs")
    if cli_name:
        run_cmd = f"uv run --project cli {cli_name} --help" if flat else f"uv run {cli_name} --help"
        typer.echo(f"  {run_cmd}   # project CLI (refresh with `make cli-schema`)")


def run_post_scaffold_install(
    target: Path,
    host_dir: Path,
    *,
    flat: bool,
    resolved: Sequence[str],
    cli_name: str | None = None,
    cli_package: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run_proc: Callable[..., Any] = subprocess.run,
) -> None:
    manual_setup = [
        "make install",
        'uv run smpy migrations new initial -m "initial schema"',
        "make migrate",
    ]
    typer.echo("\nInstalling dependencies...")
    uv_sync = ["uv", "sync"] if flat else ["uv", "sync", "--all-packages"]
    for cmd in (uv_sync, ["npm", "install"]):
        if which(cmd[0]) is None:
            typer.echo(
                f"WARNING: '{cmd[0]}' not found on PATH; skipping `{' '.join(cmd)}`. "
                "Install it and finish setup manually.",
                err=True,
            )
            echo_next_steps(target, manual_setup, resolved, cli_name=cli_name, flat=flat)
            return
        ok = (
            _sync_retrying_with_refresh(cmd, target, run_proc=run_proc)
            if cmd is uv_sync
            else _run_quietly(cmd, target, run_proc=run_proc)
        )
        if not ok:
            echo_next_steps(target, manual_setup, resolved, cli_name=cli_name, flat=flat)
            if cmd is uv_sync:
                typer.echo(
                    f"`{' '.join(cmd)}` was already retried with --refresh. If uv still cannot "
                    "find this release's packages, PyPI may not list them yet: wait a few "
                    "minutes, then run `make install`."
                )
            return

    alembic = alembic_argv(target, host_dir)
    typer.echo("Creating the database...")
    if not bootstrap_initial_migration(target, host_dir, alembic, run_proc=run_proc):
        echo_next_steps(target, manual_setup[1:], resolved, cli_name=cli_name, flat=flat)
        return
    if not _run_quietly([*alembic, "upgrade", "heads"], target, run_proc=run_proc):
        echo_next_steps(target, manual_setup[2:], resolved, cli_name=cli_name, flat=flat)
        return
    if cli_package:
        app_factory = "main:create_app" if flat else "host.main:create_app"
        schema_out = f"cli/{cli_package}/openapi.json"
        _run_quietly(
            ["uv", "run", "smpy", "openapi", "export", "--app", app_factory, "--out", schema_out],
            target,
            run_proc=run_proc,
        )
    typer.echo("\nSetup complete.")
    echo_next_steps(target, [], resolved, cli_name=cli_name, flat=flat)
