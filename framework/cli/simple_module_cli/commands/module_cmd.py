"""``smpy module`` — commands for developing a module out-of-tree (own repo)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Annotated, Any

import typer

from simple_module_cli.commands._json_output import (
    emit_json,
    redirect_stdout_to_stderr,
    scrub_text,
)
from simple_module_cli.sources._project_cli_check import missing_core_message
from simple_module_cli.tooling._module_host import (
    ModuleInfo,
    drop_source_links,
    ensure_verify_host,
    read_module_info,
    require_binary,
)

module_app = typer.Typer(help="Inspect and develop SimpleModule modules.")


def _verify_host_env() -> dict[str, str]:
    """Subprocess env for ``.smpy/verify-host`` with the caller's ``VIRTUAL_ENV`` removed."""
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    return env


def run_verify(info: ModuleInfo, *, fresh: bool = False, runner=subprocess.run) -> None:
    """Prove the module's TSX + CSS compile against a real scaffolded host.

    Output streams straight to the terminal (CI logs want the full Vite/tsc
    output); on failure we name the step and exit 1.
    """
    host = ensure_verify_host(info, fresh=fresh)
    client_app = host / "client_app"
    uv, npm = require_binary("uv"), require_binary("npm")
    env = _verify_host_env()
    steps: tuple[tuple[str, list[str], Path], ...] = (
        # The module's own node_modules first: esbuild resolves the module
        # tsconfig's `extends` (@simple-module-py/tsconfig) from there when
        # compiling pages out of the editable checkout.
        *(
            (("npm install (module)", [npm, "install"], info.root),)
            if (info.root / "package.json").is_file()
            else ()
        ),
        ("uv sync", [uv, "sync"], host),
        # Disable ancestor workspace lookup so .smpy/verify-host/client_app
        # installs standalone even inside a parent npm workspace.
        ("npm install", [npm, "install", "--workspaces=false"], client_app),
        ("gen", [uv, "run", "smpy", "gen"], host),
        *(
            (
                (
                    "api types",
                    [uv, "run", "smpy", "openapi", "gen-types", "--module", info.package_name],
                    host,
                ),
            )
            if (info.root / info.package_name / "pages" / "api.generated.ts").is_file()
            else ()
        ),
        (
            "typecheck",
            [
                uv,
                "run",
                "--no-sync",
                "python",
                "-m",
                "simple_module_hosting",
                "typecheck",
                "--host-dir=client_app",
                "--installed-only",
            ],
            host,
        ),
        # Invoke Vite directly so `npm run build` does not re-run `typecheck`.
        ("frontend build (vite)", [npm, "exec", "--no", "--", "vite", "build"], client_app),
    )
    try:
        for label, cmd, cwd in steps:
            typer.echo(f"[verify] {label}")
            if runner(cmd, cwd=cwd, env=env).returncode != 0:
                typer.echo(f"[verify] FAILED at: {label}", err=True)
                raise typer.Exit(code=1)
    finally:
        drop_source_links(host)
    typer.echo("[verify] OK — module frontend builds against a scaffolded host")


@module_app.command("verify")
def verify_command(
    fresh: bool = typer.Option(
        False, "--fresh", help="Rebuild the cached .smpy/verify-host from scratch."
    ),
) -> None:
    """Build this module's frontend inside a throwaway scaffolded host."""
    run_verify(read_module_info(Path.cwd()), fresh=fresh)


@module_app.command("build")
def build_command(
    fresh: bool = typer.Option(
        False, "--fresh", help="Rebuild the cached .smpy/verify-host from scratch."
    ),
) -> None:
    """Bundle <pkg>/assets_src/ into <pkg>/static/dist/ for static_mounts()."""
    from simple_module_cli.tooling._module_build import run_build

    run_build(read_module_info(Path.cwd()), fresh=fresh)


def _module_list_error(message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "count": 0,
        "active_count": 0,
        "modules": [],
        "error": scrub_text(message),
    }


def _collect_module_list() -> tuple[int, dict[str, Any]]:
    try:
        try:
            from simple_module_core.modules._auth_providers import provides_auth
            from simple_module_core.modules.discovery import (
                discover_modules,
                get_module_package_name,
                resolve_auth_provider,
                select_auth_provider,
                topological_sort,
            )
            from simple_module_core.runtime.exceptions import CircularDependencyError
        except ImportError:
            return 1, _module_list_error(missing_core_message("smpy module list"))

        discovered = discover_modules(strict=True)
        active = select_auth_provider(discovered, resolve_auth_provider())
        active_ids = {id(mod) for mod in active}
        try:
            ordered_active = topological_sort(active)
        except CircularDependencyError:
            ordered_active = sorted(active, key=lambda mod: mod.meta.name.lower())
        inactive = sorted(
            (mod for mod in discovered if id(mod) not in active_ids),
            key=lambda mod: mod.meta.name.lower(),
        )
        ordered = [*ordered_active, *inactive]
        items = [
            {
                "name": scrub_text(str(mod.meta.name)),
                "package": scrub_text(get_module_package_name(mod)),
                "version": scrub_text(str(mod.meta.version)),
                "active": id(mod) in active_ids,
                "route_prefix": scrub_text(str(mod.meta.route_prefix)),
                "view_prefix": scrub_text(str(mod.meta.view_prefix)),
                "admin_view_prefix": scrub_text(str(mod.meta.admin_view_prefix)),
                "depends_on": [scrub_text(str(dep)) for dep in mod.meta.depends_on],
                "optional_depends_on": [
                    scrub_text(str(dep)) for dep in mod.meta.optional_depends_on
                ],
                "provides_auth": bool(provides_auth(mod)),
                "i18n_audience": scrub_text(str(mod.meta.i18n_audience)),
            }
            for mod in ordered
        ]
    except Exception as exc:
        return 1, _module_list_error(str(exc))
    return 0, {
        "ok": True,
        "count": len(items),
        "active_count": sum(1 for item in items if item["active"]),
        "modules": items,
        "error": None,
    }


@module_app.command("list")
def list_command(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON to stdout."),
    ] = False,
) -> None:
    """List installed modules and their metadata."""
    if json_output:
        with redirect_stdout_to_stderr():
            code, payload = _collect_module_list()
        emit_json(payload)
        raise typer.Exit(code)

    code, payload = _collect_module_list()
    if code != 0:
        typer.echo(f"ERROR: {payload['error']}", err=True)
        raise typer.Exit(code)
    modules = payload["modules"]
    if not modules:
        typer.echo("No modules discovered.")
        raise typer.Exit(0)
    for item in modules:
        state = "active" if item["active"] else "inactive"
        deps = f" depends_on={','.join(item['depends_on'])}" if item["depends_on"] else ""
        typer.echo(f"{item['name']} (v{item['version']}) [{state}] {item['package']}{deps}")
    raise typer.Exit(0)
