"""``smpy add cli`` — add the project CLI package to an existing app idempotently."""

from __future__ import annotations

import tomllib
from pathlib import Path

import typer

from simple_module_cli.scaffold.case import InvalidScaffoldNameError
from simple_module_cli.scaffold.cli_assets import CliScaffoldResult, scaffold_cli_package
from simple_module_cli.sources._add_install import _fail
from simple_module_cli.sources.pins import resolve_framework_version
from simple_module_cli.sources.uv_workspace import find_workspace_root

__all__ = ["run_add_cli"]


def _resolve_project_layout(path: Path) -> tuple[Path, Path, bool]:
    """Return ``(project_root, host_dir, flat)`` for ``path``."""
    base = path.parent if path.name == "pyproject.toml" else path
    base = base.resolve()
    ws_root = find_workspace_root(base)
    if ws_root is not None and (ws_root / "host" / "pyproject.toml").is_file():
        return ws_root, ws_root / "host", False
    if (base / "pyproject.toml").is_file():
        return base, base, True
    raise _fail(f"no SimpleModule project found at {base} (missing pyproject.toml)")


def _read_app_name(root_pyproject: Path, fallback: str) -> str:
    try:
        data = tomllib.loads(root_pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return fallback
    name = data.get("project", {}).get("name")
    return str(name).strip() if isinstance(name, str) and name.strip() else fallback


def run_add_cli(
    *,
    path: Path,
    cli_name: str | None = None,
    no_sync: bool = False,
) -> CliScaffoldResult:
    """Add ``cli/`` + Makefile/CI/workspace wiring to an existing app without overwriting files."""
    project_root, host_dir, flat = _resolve_project_layout(path)
    app_name = _read_app_name(project_root / "pyproject.toml", project_root.name)
    framework_version = resolve_framework_version()

    try:
        result = scaffold_cli_package(
            project_root,
            app_name=app_name,
            framework_version=framework_version,
            cli_name=cli_name,
            flat=flat,
        )
    except InvalidScaffoldNameError as exc:
        raise _fail(str(exc)) from exc

    if result.created:
        typer.echo(f"Added project CLI '{result.cli_name}' under {project_root / 'cli'}:")
        for created in result.created:
            typer.echo(f"  created {created.relative_to(project_root)}")
    else:
        typer.echo(f"Project CLI '{result.cli_name}' is already present; no files overwritten.")

    if result.skipped:
        typer.echo("Preserved existing files:")
        for skipped in result.skipped:
            typer.echo(f"  skipped {skipped.relative_to(project_root)}")

    if result.workspace_updated:
        typer.echo("Updated pyproject.toml workspace membership for cli/.")
    if result.makefile_updated:
        typer.echo("Added cli-schema and ci-cli-schema-fresh targets to Makefile.")

    if not result.has_api_tokens:
        host_flag = "--path ." if flat else "--path host"
        host_toml = (
            "pyproject.toml" if flat else str(host_dir.relative_to(project_root) / "pyproject.toml")
        )
        typer.echo(
            f"\nNote: simple_module_api_tokens is not declared in {host_toml}."
            "\nTo mint API tokens for the CLI, complete these steps:"
        )
        typer.echo(
            "  1. Add the dependency:  "
            f"uv run smpy add simple_module_api_tokens=={framework_version} {host_flag}"
        )
        typer.echo('  2. If SM_MODULES_ENABLED is set, include "ApiTokens" in it.')
        typer.echo(
            "  3. Generate and apply its migration:\n"
            '       uv run smpy migrations new api_tokens -m "add api_tokens"\n'
            "       make migrate"
        )

    typer.echo("\nNext steps:")
    if not no_sync:
        typer.echo("  make install")
    typer.echo("  make cli-schema")
    run_cmd = (
        f"uv run --project cli {result.cli_name} --help"
        if flat
        else f"uv run {result.cli_name} --help"
    )
    typer.echo(f"  {run_cmd}")
    return result
