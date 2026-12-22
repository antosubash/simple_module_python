"""Root `smpy` Typer app — scaffolders + plugin mount.

Built-in commands:
  smpy new
  smpy add
  smpy update
  smpy fix-imports
  smpy create-host
  smpy create-module
  smpy skills add / list / update

Plugins discovered via the ``simple_module_cli.cli_plugins`` entry-point
group are mounted as named subgroups (e.g. ``smpy host gen-pages``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from simple_module_cli.commands._json_output import redirect_stdout_to_stderr
from simple_module_cli.commands._module_errors import circular_dependency_message
from simple_module_cli.commands.add_cmd import add_module, run_add
from simple_module_cli.commands.dev_cmd import dev_command
from simple_module_cli.commands.docker_cmd import docker_app
from simple_module_cli.commands.doctor_cmd import doctor_command
from simple_module_cli.commands.fix_imports_cmd import fix_imports
from simple_module_cli.commands.gen_cmd import gen_command
from simple_module_cli.commands.migrations_cmd import migrations_app
from simple_module_cli.commands.module_cmd import module_app
from simple_module_cli.commands.new import new_project
from simple_module_cli.commands.openapi_cmd import openapi_app
from simple_module_cli.commands.plugins import discover_and_mount
from simple_module_cli.commands.schedule_cmd import schedule_app
from simple_module_cli.commands.skills_cmd import app as skills_app
from simple_module_cli.commands.update_cmd import update_modules
from simple_module_cli.scaffold._env import find_env_root, resolve_module_tenancy
from simple_module_cli.scaffold.case import to_kebab_case
from simple_module_cli.scaffold.scaffolding import create_host as _create_host
from simple_module_cli.scaffold.scaffolding import create_module as _create_module
from simple_module_cli.scaffold.scaffolding import (
    is_inside_existing_repo,
    resolve_framework_version,
)
from simple_module_cli.sources import _add_install
from simple_module_cli.sources._project_cli_check import warn_if_not_the_apps_cli
from simple_module_cli.sources.uv_workspace import find_workspace_root, is_workspace_member

app = typer.Typer(
    help="SimpleModule developer CLI.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"smpy {resolve_framework_version()}")
        raise typer.Exit()


@app.callback()
def _check_project_cli(
    ctx: typer.Context,
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the installed smpy CLI version and exit.",
        ),
    ] = False,
) -> None:
    warn_if_not_the_apps_cli(ctx.invoked_subcommand, resolve_framework_version(), Path.cwd())


app.command("new")(new_project)
app.command("gen")(gen_command)
app.command("dev")(dev_command)
app.command("add")(add_module)
app.command("update")(update_modules)
app.command("fix-imports")(fix_imports)
app.add_typer(docker_app, name="docker")
app.add_typer(skills_app, name="skills")
app.add_typer(module_app, name="module")
app.add_typer(openapi_app, name="openapi")
app.add_typer(migrations_app, name="migrations")
app.add_typer(schedule_app, name="schedule")


app.command("doctor")(doctor_command)


@app.command("create-host")
def create_host(
    name: Annotated[str, typer.Argument(help="Host project name.")],
    dest: Annotated[
        Path | None,
        typer.Option("--dest", help="Destination directory. Defaults to ./<name>."),
    ] = None,
    modules: Annotated[
        str,
        typer.Option(
            "--with",
            help="Comma-separated module names to declare as deps (e.g. Auth,Dashboard).",
        ),
    ] = "",
    git_module: Annotated[
        list[str] | None,
        typer.Option(
            "--git-module",
            help="git+URL[@ref][#subdirectory=dir] module source; repeatable. "
            "Multi-module repos need an explicit #subdirectory here.",
        ),
    ] = None,
) -> None:
    """Scaffold a new SimpleModule host project at ./<NAME>."""
    target = dest or Path.cwd() / name
    selected = [m.strip() for m in modules.split(",") if m.strip()]
    try:
        # Pin the host's framework + module deps to the installed framework
        # version so the generated host's first `uv sync` resolves (the
        # template's >=1.0,<2.0 / >=0.1,<1.0 ranges don't exist pre-1.0). The
        # workspace `smpy new` path rewrites these via _rewrite_pyproject, but
        # standalone create-host never did — see GH #206.
        _create_host(
            target,
            name=name,
            modules=selected,
            framework_version=resolve_framework_version(),
        )
    except FileExistsError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    # create-host is non-interactive: multi-module repos need #subdirectory.
    for spec in git_module or []:
        run_add(spec, pyproject=target / "pyproject.toml", no_sync=True, assume_yes=True)

    typer.echo(f"Created host '{name}' at {target}")
    if selected:
        typer.echo(f"Declared modules: {', '.join(selected)}")
    typer.echo("\nNext steps:")
    typer.echo(f"  cd {target}")
    typer.echo("  cp .env.example .env")
    typer.echo("  make install")
    typer.echo('  uv run smpy migrations new initial -m "initial schema"')
    typer.echo("  make migrate")
    typer.echo("  make dev")


def _app_host(target: Path) -> Path | None:
    """Host owning a newly scaffolded workspace member, or None outside an app."""
    root = find_workspace_root(target.parent)
    if root is None:
        return None
    host = root / "host"
    if not (host / "pyproject.toml").is_file() or not is_workspace_member(host, target):
        return None
    return host


def _echo_app_next_steps(package: str, *, has_cli: bool = False) -> None:
    """The module lives in an app's workspace: wire it in with the app's own commands.

    Never ``uv sync`` inside the module: that syncs the module alone and
    uninstalls the rest of the app from the shared venv (GH #916).
    """
    typer.echo("\nNext step (from the app root): generate and review the migration, then apply it:")
    typer.echo(f'  uv run smpy migrations new {package} -m "init"')
    typer.echo("  make migrate")
    if has_cli:
        typer.echo("Refresh the project CLI's bundled schema so it knows the new routes:")
        typer.echo("  make cli-schema")
    typer.echo("Then restart `make dev`: modules are discovered at start-up, not on reload.")


@app.command("create-module")
def create_module(
    name: Annotated[str, typer.Argument(help="Module name (any case).")],
    dest: Annotated[
        Path | None,
        typer.Option("--dest", help="Destination dir. Defaults to ./simple_module_<name>."),
    ] = None,
    standalone: Annotated[
        bool,
        typer.Option(
            "--standalone",
            help="Emit the module's own .github/ CI + PyPI publish workflows. "
            "By default they are omitted when the module lands inside an "
            "existing repo/host (nested workflows never run there).",
        ),
    ] = False,
    with_settings: Annotated[
        bool, typer.Option("--with-settings", help="Include DB-backed settings and services.")
    ] = False,
    tenancy: Annotated[
        bool | None,
        typer.Option(
            "--tenancy/--no-tenancy",
            help="Scope the sample entity to the request's organisation. "
            "Default: follow the app's SM_MULTI_TENANT (process env, then .env, "
            "then .env.example).",
        ),
    ] = None,
) -> None:
    """Scaffold a publishable SimpleModule module package."""
    slug = to_kebab_case(name)
    package = slug.replace("-", "_")
    target = dest or Path.cwd() / f"simple_module_{package}"
    # An in-repo module (the documented modules/* layout) gets no .github/ and
    # uses host-generated JS configs: nested workflows never run and publish.yml
    # is a PyPI footgun. --standalone forces the standalone layout for a module
    # that lives in its own repo. See GH #210.
    standalone_mode = standalone or not is_inside_existing_repo(target)
    tenant_scoped, app_multi_tenant = resolve_module_tenancy(tenancy, find_env_root(target.parent))
    try:
        # Pin framework deps to the installed framework version so the module
        # resolves against the app that created it (the template's >=1.0,<2.0
        # ranges don't exist on PyPI pre-1.0). See GH #195.
        _create_module(
            target,
            name=name,
            framework_version=resolve_framework_version(),
            standalone=standalone_mode,
            with_settings=with_settings,
            tenancy=tenant_scoped,
        )
    except FileExistsError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Created module 'simple_module_{package}' at {target}")
    if tenant_scoped:
        typer.echo(
            "Tenant-scoped: each organisation sees only its own rows "
            "(MultiTenantMixin + require_tenant()). Pass --no-tenancy to share them."
        )
    elif app_multi_tenant:
        typer.echo(
            "Not tenant-scoped (--no-tenancy) in a multi-tenant app: its rows are "
            "shared by all organisations. Drop --no-tenancy to scope them."
        )
    if not standalone_mode:
        typer.echo(
            "Skipped .github/ workflows: this module is inside an existing repo, "
            "where nested workflows never run. Use --standalone to emit them."
        )
    host = _app_host(target)
    if host is not None:
        run_add(str(target.resolve()), pyproject=host / "pyproject.toml", no_sync=True)
        _add_install.sync_project(host, _add_install._default_exec_runner)
        _echo_app_next_steps(package, has_cli=(host.parent / "cli").is_dir())
    else:
        typer.echo("\nNext steps:")
        typer.echo(f"  cd {target}")
        typer.echo("  uv sync --extra dev")
        typer.echo("  uv run pytest")
        typer.echo("  uv run smpy module verify")
        typer.echo(
            "\nThe pages ship sample API types (pages/api.generated.ts). "
            "Verify refreshes them; run it after any endpoint change."
        )


with redirect_stdout_to_stderr():
    discover_and_mount(app)


def main() -> None:
    """Entry point for the `smpy` console script."""
    try:
        app()
    except Exception as exc:
        if not _is_circular_dependency(exc):
            raise
        typer.echo(f"ERROR: {circular_dependency_message(exc)}", err=True)
        raise SystemExit(1) from None


def _is_circular_dependency(exc: Exception) -> bool:
    """A module cycle, wherever discovery hit it (``smpy doctor``, ``gen``, ``dev``...)."""
    try:
        from simple_module_core.runtime.exceptions import CircularDependencyError
    except ImportError:
        return False
    return isinstance(exc, CircularDependencyError)


if __name__ == "__main__":
    main()
