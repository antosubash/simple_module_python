"""``smpy openapi`` — export the host's OpenAPI document without a server (#456).

The app is built in process with ``create_app`` and its schema is written to a
file, so CI can generate API clients from a checkout. ``simple_module_hosting``
is imported inside the command: the CLI package depends only on typer and
tomlkit (``test_no_framework_deps``), and the hosting stack exists only in a
host's environment (run via ``uv run smpy openapi export``).

``gen-types`` (#504) turns each module's slice of the same schema into
``<package>/pages/api.generated.ts`` for the typed frontend client.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from simple_module_cli.tooling.openapi_types import (
    GenTypesError,
    filter_operations,
    generate,
    module_targets,
)

openapi_app = typer.Typer(help="OpenAPI schema tools.", no_args_is_help=True)

_ModuleOption = Annotated[
    list[str] | None,
    typer.Option("--module", help="Only this module (package or ModuleMeta name). Repeatable."),
]


def _project_root(*, set_env: bool = True) -> Path:
    project_root = Path(os.environ.get("SM_PROJECT_ROOT") or Path.cwd())
    if set_env:
        os.environ.setdefault("SM_PROJECT_ROOT", str(project_root))
    return project_root


def _build_app(project_root: Path) -> Any:
    """The host app, built in process; never serves a request."""
    try:
        from simple_module_core.settings.dotenv import load_dotenv_into_environ
        from simple_module_hosting import create_app, merge_host_settings
    except ImportError:
        typer.echo(
            "error: simple_module_hosting is not installed — run this from a host "
            "project (`uv run smpy openapi ...`).",
            err=True,
        )
        raise typer.Exit(code=1) from None

    def warn(reason: str) -> None:
        typer.echo(
            f"warning: {reason}; using environment and defaults for api_title / api_version.",
            err=True,
        )

    load_dotenv_into_environ(project_root / ".env")
    # Never serves requests: an unreachable database must not fail the export.
    return create_app(merge_host_settings(strict=False, warn_unavailable=warn))


def load_app_from_spec(spec: str, project_root: Path, *, offline: bool = True) -> Any:
    """Import ``module:factory`` (or ``module:app``), raising ``RuntimeError`` on error."""
    if ":" not in spec:
        raise RuntimeError(
            f"invalid --app value {spec!r}; expected 'module:factory' (e.g. host.main:create_app)."
        )
    module_name, attr_name = spec.split(":", 1)
    module_name, attr_name = module_name.strip(), attr_name.strip()
    if not module_name or not attr_name:
        raise RuntimeError(
            f"invalid --app value {spec!r}; expected 'module:factory' (e.g. host.main:create_app)."
        )

    from contextlib import nullcontext

    if offline:
        try:
            from simple_module_hosting.boot.host import offline_app_build
        except ImportError as exc:
            raise RuntimeError(
                "simple_module_hosting is not installed — run this from a host project."
            ) from exc
        build_ctx: Any = offline_app_build()
    else:
        build_ctx = nullcontext()

    root_str = str(project_root.resolve())
    added_path = root_str not in sys.path
    if added_path:
        sys.path.insert(0, root_str)
    prev_cwd = Path.cwd()
    try:
        with build_ctx:
            try:
                mod = importlib.import_module(module_name)
            except Exception as exc:
                raise RuntimeError(f"could not import {module_name!r}: {exc}") from exc
            if not hasattr(mod, attr_name):
                raise RuntimeError(f"module {module_name!r} has no attribute {attr_name!r}.")
            target = getattr(mod, attr_name)
            if hasattr(target, "openapi"):
                app = target
            elif callable(target):
                try:
                    app = target()
                except Exception as exc:
                    raise RuntimeError(f"calling {spec!r} failed: {exc}") from exc
            else:
                raise RuntimeError(f"{spec!r} is neither a FastAPI app nor a callable factory.")
    finally:
        os.chdir(prev_cwd)
        if added_path and root_str in sys.path:
            sys.path.remove(root_str)

    if not hasattr(app, "openapi"):
        raise RuntimeError(f"{spec!r} did not return a FastAPI application.")
    return app


def _load_app_from_spec(spec: str, project_root: Path) -> Any:
    """Import ``module:factory`` (or ``module:app``) offline without touching a DB."""
    try:
        return load_app_from_spec(spec, project_root, offline=True)
    except RuntimeError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from None


@openapi_app.command("export")
def export(
    out: Annotated[Path, typer.Option("--out", help="File to write.")] = Path("openapi.json"),
    module: _ModuleOption = None,
    app_factory: Annotated[
        str | None,
        typer.Option(
            "--app",
            help=(
                "Import path 'module:factory' (or 'module:app') to export the real host "
                "app offline, including host routers and customize."
            ),
        ),
    ] = None,
) -> None:
    """Write the host's OpenAPI document (``/api/**`` only) to ``--out``."""
    out_path = out.resolve()
    project_root = _project_root(set_env=not app_factory)
    host_app = (
        _load_app_from_spec(app_factory, project_root) if app_factory else _build_app(project_root)
    )
    schema = host_app.openapi()
    paths = schema.get("paths")
    if isinstance(paths, dict) and any(not p.startswith("/api/") for p in paths):
        schema = {**schema, "paths": {p: v for p, v in paths.items() if p.startswith("/api/")}}
    if module:
        schema = filter_operations(schema, module)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(schema, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    typer.echo(f"wrote {out} ({len(schema.get('paths', {}))} paths)")


@openapi_app.command("gen-types")
def gen_types(module: _ModuleOption = None) -> None:
    """Write API types and the ``api`` client to ``<package>/pages/api.generated.ts``.

    Without ``--module``: every module that already has the file. Needs Node
    (``npx``) unless ``openapi-typescript`` is installed in the project.
    """
    project_root = _project_root()
    app = _build_app(project_root)
    try:
        targets = module_targets(app.state.sm.modules, project_root, module or [])
        results = generate(app.openapi(), targets, project_root)
    except GenTypesError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    if not results:
        typer.echo("no module has pages/api.generated.ts; pass --module to start one")
    for target, changed, untyped in results:
        state = "wrote" if changed else "unchanged"
        shown = target.output.resolve()
        if shown.is_relative_to(project_root.resolve()):
            shown = shown.relative_to(project_root.resolve())
        typer.echo(f"{state} {shown}")
        for op in untyped:
            typer.echo(f"  untyped response: {op} (add response_model=)", err=True)
