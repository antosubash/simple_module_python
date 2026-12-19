"""``smpy cache`` — clear or prune the configured cache store (GH #1458).

``simple_module_hosting`` is imported lazily inside command bodies so the
standalone ``simple_module_cli`` package stays free of framework dependencies.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Any

import typer

from simple_module_cli.commands._app_loader import load_host_app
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


def _load_app(app_spec: str | None) -> Any:
    return load_host_app(app_spec, offline=False, command_name="cache")


async def _run_clear(
    host_app: Any, *, store: str | None, prefix: str | None, clear_all: bool
) -> int:
    async with host_app.router.lifespan_context(host_app):
        manager = host_app.state.sm.cache
        if clear_all:
            return int(await manager.flush_all(store=store))
        if prefix is not None:
            return int(await manager.store(store).store.flush(prefix=prefix))
        return int(await manager.flush_app(store=store))


async def _run_prune(host_app: Any, *, store: str | None) -> int:
    async with host_app.router.lifespan_context(host_app):
        return int(await host_app.state.sm.cache.prune(store=store))


def _finish(json_output: bool, code: int, payload: dict[str, Any], message: str) -> None:
    if json_output:
        emit_json(payload)
    elif code == 0:
        typer.echo(message)
    else:
        typer.echo(f"error: {payload['error']}", err=True)
    if code != 0:
        raise typer.Exit(code)


def _execute_action(
    *,
    json_output: bool,
    action: str,
    store: str | None,
    runner: Callable[[Any], int],
    extra: dict[str, Any],
    app_factory: str | None,
    message_fn: Callable[[int], str],
) -> None:
    def _exec() -> tuple[int, dict[str, Any]]:
        try:
            host_app = _load_app(app_factory)
            deleted = runner(host_app)
        except Exception as exc:
            return 1, {
                "ok": False,
                "action": action,
                "store": store or "default",
                **extra,
                "deleted": 0,
                "error": scrub_text(str(exc)),
            }
        return 0, {
            "ok": True,
            "action": action,
            "store": store or "default",
            **extra,
            "deleted": deleted,
            "error": None,
        }

    if json_output:
        with redirect_stdout_to_stderr():
            code, payload = _exec()
    else:
        code, payload = _exec()
    _finish(json_output, code, payload, message_fn(payload["deleted"]))


@cache_app.command("clear")
def clear_cache(
    store: _StoreOption = None,
    prefix: Annotated[
        str | None,
        typer.Option(
            "--prefix",
            help=(
                "Delete entries matching a raw storage key prefix, bypassing app scoping "
                "(e.g. a:myapp:t:default:)."
            ),
        ),
    ] = None,
    clear_all: Annotated[
        bool,
        typer.Option("--all", help="Delete every entry in the store, ignoring app prefix."),
    ] = False,
    app_factory: _AppOption = None,
    json_output: _JsonOption = False,
) -> None:
    """Clear cache entries (app scope by default, or entire store with ``--all``)."""
    if clear_all and prefix is not None:
        _finish(
            json_output,
            1,
            {
                "ok": False,
                "action": "clear",
                "deleted": 0,
                "error": "Cannot combine --all with --prefix",
            },
            "",
        )
    if prefix == "":
        _finish(
            json_output,
            1,
            {
                "ok": False,
                "action": "clear",
                "deleted": 0,
                "error": "Prefix must not be empty (use --all to clear the entire store)",
            },
            "",
        )
    _execute_action(
        json_output=json_output,
        action="clear",
        store=store,
        runner=lambda app: asyncio.run(
            _run_clear(app, store=store, prefix=prefix, clear_all=clear_all)
        ),
        extra={"prefix": prefix, "all": clear_all},
        app_factory=app_factory,
        message_fn=lambda n: f"Cleared {n} cache entr{'y' if n == 1 else 'ies'}.",
    )


@cache_app.command("prune")
def prune_cache(
    store: _StoreOption = None,
    app_factory: _AppOption = None,
    json_output: _JsonOption = False,
) -> None:
    """Remove expired entries from the configured cache store."""
    _execute_action(
        json_output=json_output,
        action="prune",
        store=store,
        runner=lambda app: asyncio.run(_run_prune(app, store=store)),
        extra={},
        app_factory=app_factory,
        message_fn=lambda n: f"Pruned {n} expired cache {'entry' if n == 1 else 'entries'}.",
    )
