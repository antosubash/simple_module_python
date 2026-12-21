"""``smpy new`` Typer command — flag-driven or interactive scaffolder."""

from __future__ import annotations

import shutil
import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from simple_module_cli.commands._new_setup import (
    alembic_argv as _alembic_argv,  # noqa: F401
)
from simple_module_cli.commands._new_setup import (
    bootstrap_initial_migration,
    echo_next_steps,
    run_post_scaffold_install,
)
from simple_module_cli.commands.add_cmd import run_add
from simple_module_cli.scaffold.app_project import create_app_project
from simple_module_cli.scaffold.case import (
    InvalidScaffoldNameError,
    to_kebab_case,
    to_snake_case,
    validate_scaffold_name,
)
from simple_module_cli.scaffold.cli_assets import validate_cli_name
from simple_module_cli.scaffold.wizard import run_wizard
from simple_module_cli.sources._version_check import warn_if_outdated
from simple_module_cli.sources.catalog import expand_deps, preset_modules
from simple_module_cli.sources.pins import resolve_framework_version

__all__ = ["new_project"]


def _bootstrap_initial_migration(target: Path, host_dir: Path, alembic: list[str]) -> bool:
    return bootstrap_initial_migration(target, host_dir, alembic, run_proc=subprocess.run)


class Db(StrEnum):
    sqlite = "sqlite"
    postgres = "postgres"


class Preset(StrEnum):
    minimal = "minimal"
    standard = "standard"
    full = "full"


def new_project(
    name: Annotated[str, typer.Argument(help="App name (used for directory + package).")],
    dest: Annotated[
        Path | None,
        typer.Option("--dest", help="Destination directory. Defaults to ./<name>."),
    ] = None,
    db: Annotated[
        Db,
        typer.Option("--db", help="Database backend to configure in .env.example."),
    ] = Db.sqlite,
    tenancy: Annotated[
        bool,
        typer.Option("--tenancy/--no-tenancy", help="Enable the multi-tenant middleware."),
    ] = False,
    preset: Annotated[
        Preset | None,
        typer.Option("--preset", help="Module preset. Combine with --with."),
    ] = None,
    extra: Annotated[
        str,
        typer.Option(
            "--with",
            help="Comma-separated extra modules (e.g. background_tasks,file_storage).",
        ),
    ] = "",
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip interactive prompts; accept defaults."),
    ] = False,
    no_install: Annotated[
        bool,
        typer.Option(
            "--no-install",
            help=("Skip 'uv sync' / 'npm install' / initial alembic migration after scaffolding."),
        ),
    ] = False,
    flat: Annotated[
        bool,
        typer.Option(
            "--flat",
            help=(
                "Skip the modules/ directory and sample module. Use when the host "
                "will only consume published modules and never author its own."
            ),
        ),
    ] = False,
    sample: Annotated[
        bool,
        typer.Option(
            "--sample/--no-sample",
            help="Include the sample `hello` module in a workspace app (not used with --flat).",
        ),
    ] = True,
    include_cli: Annotated[
        bool,
        typer.Option(
            "--cli/--no-cli",
            help="Scaffold a project CLI under cli/ and include simple_module_api_tokens.",
        ),
    ] = True,
    cli_name: Annotated[
        str | None,
        typer.Option(
            "--cli-name",
            help="Override the project CLI command name (defaults to the app slug).",
        ),
    ] = None,
    git_module: Annotated[
        list[str] | None,
        typer.Option(
            "--git-module",
            help="git+URL[@ref][#subdirectory=dir] module source; repeatable.",
        ),
    ] = None,
) -> None:
    """Scaffold a new SimpleModule app, optionally with background jobs."""
    try:
        validate_scaffold_name(name)
        if include_cli:
            validate_cli_name(cli_name if cli_name is not None else name)
    except InvalidScaffoldNameError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    warn_if_outdated(resolve_framework_version())
    pypi_name = to_kebab_case(name)
    if pypi_name != name:
        typer.echo(f"Normalizing PyPI name to {pypi_name!r}.")
    target = dest or Path.cwd() / name
    extra_list = [m.strip() for m in extra.split(",") if m.strip()]
    flag_driven = preset is not None or bool(extra_list)

    wizard_git: list[str] = []
    if yes or flag_driven:
        chosen, dropped = preset_modules((preset or Preset.standard).value, extra_list)
        for dropped_name in dropped:
            typer.echo(
                f"Left out {dropped_name}: the selected auth provider signs users in "
                f"(add `--with {dropped_name}` to install it as well)."
            )
        try:
            resolved, added = expand_deps(chosen)
        except KeyError as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        for added_name, required_by in added:
            typer.echo(f"Added {added_name} (required by {required_by})")
        db_final, tenancy_final = db.value, tenancy
    else:
        try:
            db_final, tenancy_final, resolved, wizard_git = run_wizard(
                default_db=db.value, default_tenancy=tenancy
            )
        except typer.Abort:
            typer.echo("Aborted.", err=True)
            raise typer.Exit(code=1) from None

    if tenancy_final:
        resolved, _ = expand_deps([*resolved, "tenants"])
    if include_cli:
        resolved, _ = expand_deps([*resolved, "api_tokens"])

    try:
        host_dir, preserved = create_app_project(
            target,
            name=name,
            db=db_final,
            tenancy=tenancy_final,
            selected=resolved,
            flat=flat,
            include_cli=include_cli,
            cli_name=cli_name,
            sample=sample,
        )
    except FileExistsError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    for spec in [*(git_module or []), *wizard_git]:
        run_add(
            spec,
            pyproject=host_dir / "pyproject.toml",
            no_sync=True,
            assume_yes=yes,
        )

    typer.echo(f"Created app '{name}' at {target}")
    typer.echo(f"Modules: {', '.join(resolved)}")
    if preserved:
        typer.echo(
            "\nPreserved existing files (scaffold's versions were skipped — "
            "merge by hand if you want their contents):"
        )
        for path in preserved:
            rel = path.relative_to(target) if path.is_relative_to(target) else path
            typer.echo(f"  {rel}")
    typer.echo("\nGenerated secrets were written to .env (gitignored), not .env.example.")

    resolved_cli_name = to_kebab_case(cli_name or name) if include_cli else None
    resolved_cli_pkg = f"{to_snake_case(resolved_cli_name)}_cli" if resolved_cli_name else None
    manual_setup = [
        "make install",
        'uv run smpy migrations new initial -m "initial schema"',
        "make migrate",
    ]
    if no_install:
        echo_next_steps(target, manual_setup, resolved, cli_name=resolved_cli_name, flat=flat)
        return

    run_post_scaffold_install(
        target,
        host_dir,
        flat=flat,
        resolved=resolved,
        cli_name=resolved_cli_name,
        cli_package=resolved_cli_pkg,
        which=shutil.which,
        run_proc=subprocess.run,
    )
