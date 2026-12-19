"""``smpy cache`` — clear or prune the configured cache store (GH #1458).

``simple_module_hosting`` is imported lazily inside command bodies so the
standalone ``simple_module_cli`` package stays free of framework dependencies.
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

cache_app = typer.Typer(help="Clear or prune application cache entries.", no_args_is_help=True)

_AppOption = Annotated[
    str | None,
    typer.Option(
        "--app",
        help="Import path 'module:factory' (or 'module:app') for a custom host app.",
    ),
]
_StoreOption = Annotated[
    str | None,
    typer.Option("--store", help="Named cache store to target (defaults to default store)."),
]
_JsonOption = Annotated[
    bool,
    typer.Option("--json", help="Emit result as JSON on stdout."),
]


def _project_root(*, set_env: bool = True) -> Path:
    root = Path(os.environ.get("SM_PROJECT_ROOT") or Path.cwd())
    if set_env:
        os.environ.setdefault("SM_PROJECT_ROOT", str(root))
    return root


def _build_app(project_root: Path) -> Any:
    try:
        from simple_module_core.settings.dotenv import load_dotenv_into_environ
        from simple_module_hosting import create_app, merge_host_settings
    except ImportError as exc:
        raise RuntimeError(
            "simple_module_hosting is not installed — run this from a host "
            "project (`uv run smpy cache ...`)."
        ) from exc

    def warn(reason: str) -> None:
        typer.echo(f"warning: {reason}", err=True)

    load_dotenv_into_environ(project_root / ".env")
    settings = merge_host_settings(strict=True, warn_unavailable=warn)
    settings.in_process_scheduler = False
    return create_app(settings)


def _load_app(app_spec: str | None) -> Any:
    project_root = _project_root(set_env=not app_spec)
    if app_spec is None:
        return _build_app(project_root)
    from simple_module_cli.commands.openapi_cmd import load_app_from_spec

    app = load_app_from_spec(app_spec, project_root, offline=False)
    if hasattr(getattr(app, "state", None), "sm"):
        app.state.sm.settings.in_process_scheduler = False
    return app


async def _run_clear(
    host_app: Any, *, store: str | None, prefix: str | None, clear_all: bool
) -> int:
    async with host_app.router.lifespan_context(host_app):
        manager = host_app.state.sm.cache
        repo = manager.store(store)
        if clear_all:
            return int(await repo.store.flush(prefix=None))
        target_prefix = prefix
        if target_prefix is None:
            app_prefix = getattr(manager, "prefix", "") or ""
            target_prefix = f"{app_prefix}:" if app_prefix else None
        return int(await repo.store.flush(prefix=target_prefix))


async def _run_prune(host_app: Any, *, store: str | None) -> int:
    async with host_app.router.lifespan_context(host_app):
        return int(await host_app.state.sm.cache.store(store).prune())


def _finish(json_output: bool, code: int, payload: dict[str, Any], message: str) -> None:
    if json_output:
        emit_json(payload)
    elif code == 0:
        typer.echo(message)
    else:
        typer.echo(f"error: {payload['error']}", err=True)
    if code != 0:
        raise typer.Exit(code)


@cache_app.command("clear")
def clear_cache(
    store: _StoreOption = None,
    prefix: Annotated[
        str | None,
        typer.Option("--prefix", help="Delete only entries starting with this key prefix."),
    ] = None,
    clear_all: Annotated[
        bool,
        typer.Option("--all", help="Delete every entry in the store, ignoring app prefix."),
    ] = False,
    app_factory: _AppOption = None,
    json_output: _JsonOption = False,
) -> None:
    """Clear cache entries (app prefix by default, or entire store with ``--all``)."""
    if clear_all and prefix is not None:
        payload = {
            "ok": False,
            "action": "clear",
            "deleted": 0,
            "error": "Cannot combine --all with --prefix",
        }
        _finish(json_output, 1, payload, "")

    def _exec() -> tuple[int, dict[str, Any]]:
        try:
            host_app = _load_app(app_factory)
            deleted = asyncio.run(
                _run_clear(host_app, store=store, prefix=prefix, clear_all=clear_all)
            )
        except Exception as exc:
            return 1, {
                "ok": False,
                "action": "clear",
                "store": store or "default",
                "prefix": prefix,
                "all": clear_all,
                "deleted": 0,
                "error": scrub_text(str(exc)),
            }
        return 0, {
            "ok": True,
            "action": "clear",
            "store": store or "default",
            "prefix": prefix,
            "all": clear_all,
            "deleted": deleted,
            "error": None,
        }

    if json_output:
        with redirect_stdout_to_stderr():
            code, payload = _exec()
    else:
        code, payload = _exec()
    _finish(
        json_output,
        code,
        payload,
        f"Cleared {payload['deleted']} cache entr{'y' if payload['deleted'] == 1 else 'ies'}.",
    )


@cache_app.command("prune")
def prune_cache(
    store: _StoreOption = None,
    app_factory: _AppOption = None,
    json_output: _JsonOption = False,
) -> None:
    """Remove expired entries from the configured cache store."""

    def _exec() -> tuple[int, dict[str, Any]]:
        try:
            host_app = _load_app(app_factory)
            deleted = asyncio.run(_run_prune(host_app, store=store))
        except Exception as exc:
            return 1, {
                "ok": False,
                "action": "prune",
                "store": store or "default",
                "deleted": 0,
                "error": scrub_text(str(exc)),
            }
        return 0, {
            "ok": True,
            "action": "prune",
            "store": store or "default",
            "deleted": deleted,
            "error": None,
        }

    if json_output:
        with redirect_stdout_to_stderr():
            code, payload = _exec()
    else:
        code, payload = _exec()
    count = payload["deleted"]
    noun = "entry" if count == 1 else "entries"
    _finish(json_output, code, payload, f"Pruned {count} expired cache {noun}.")
