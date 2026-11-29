"""Provider descriptor, context, and shared execution helpers for curated commands."""

from __future__ import annotations

import contextlib
import json
import os
import sys
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

import click
import httpx

from simple_module_remote.config.environments import Environment
from simple_module_remote.generate.confirm import confirm_protected
from simple_module_remote.generate.context import RunContext
from simple_module_remote.generate.emit import (
    ERROR_BODY_CHARS,
    print_error,
    render_values,
    say,
    say_server,
)
from simple_module_remote.generate.execute import SAFE_METHODS
from simple_module_remote.generate.operations import Operation
from simple_module_remote.http.client import ApiClient
from simple_module_remote.http.errors import (
    EXIT_USAGE,
    ApiError,
    UnsafePathError,
    exit_code_for,
    is_success,
)
from simple_module_remote.output.reasons import os_reason
from simple_module_remote.output.render import OUTPUT_FORMATS

if TYPE_CHECKING:
    from simple_module_remote.commands.runtime import AppState

__all__ = [
    "CuratedContext",
    "CuratedError",
    "CuratedProvider",
    "HiddenProvider",
    "mutation_options",
    "output_options",
    "safe_segment",
]

DRY_RUN = object()


class CuratedError(Exception):
    """Raised when curated provider configuration or registration is invalid."""


@dataclass(frozen=True)
class HiddenProvider:
    """A curated provider that was not mounted for the active schema."""

    name: str
    tag: str
    reason: str


@dataclass(frozen=True)
class CuratedProvider:
    """Descriptor for a curated command group mounted onto one OpenAPI tag."""

    name: str
    tag: str
    required_operations: tuple[str, ...]
    register: Callable[[click.Group, CuratedContext], None]


def safe_segment(value: str, label: str = "identifier") -> str:
    """Validate and percent-encode a single URL path segment."""
    if not value or "/" in value or "\\" in value or value in (".", ".."):
        raise click.UsageError(f"invalid {label} {value!r}: must be a single path segment")
    return quote(value, safe="")


def output_options(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Attach standard ``-o/--output``, ``--columns`` and ``-q/--quiet`` flags."""
    fn = click.option(
        "-q", "--quiet", is_flag=True, help="Print identifiers only (same as -o id)."
    )(fn)
    fn = click.option("--columns", default=None, help="Comma-separated columns for table output.")(
        fn
    )
    return click.option(
        "-o",
        "--output",
        type=click.Choice(OUTPUT_FORMATS),
        default=None,
        help="Output format (table, json, yaml, id).",
    )(fn)


def mutation_options(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Attach standard ``--yes`` and ``--dry-run`` flags for mutating curated commands."""
    fn = click.option("--dry-run", is_flag=True, help="Print the request without sending it.")(fn)
    return click.option(
        "--yes", is_flag=True, help="Skip confirmation on a protected environment."
    )(fn)


def _quiet_stdout() -> None:
    with contextlib.suppress(OSError, ValueError, AttributeError):
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


class CuratedContext:
    """Runtime helpers handed to curated command providers."""

    def __init__(
        self,
        state: AppState,
        operations: Mapping[str, Operation],
        provider_name: str = "",
    ) -> None:
        self.state = state
        self.operations = operations
        self.provider_name = provider_name

    def select(self) -> tuple[Environment, bool]:
        return self.state.select()

    def run_context(
        self, env: Environment | None = None, explicit: bool | None = None
    ) -> RunContext:
        if env is None or explicit is None:
            env, explicit = self.state.select()
        return self.state.run_context(env, explicit)

    def dry_run_line(
        self,
        run_ctx: RunContext,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
    ) -> None:
        url = run_ctx.env.url.rstrip("/") + path
        if params:
            url += "?" + urlencode(params, doseq=True)
        run_ctx.stdout.write(f"{method.upper()} {url}\n")
        if json_body is not None:
            run_ctx.stdout.write(json.dumps(json_body, indent=2, ensure_ascii=False) + "\n")

    def confirm(
        self,
        run_ctx: RunContext,
        *,
        method: str,
        path: str,
        yes: bool,
        mutation: bool = True,
        op_confirm: bool = False,
        op_safe: bool = False,
    ) -> None:
        confirm_protected(
            run_ctx.env,
            mutation=mutation,
            op_confirm=op_confirm,
            op_safe=op_safe,
            yes=yes,
            interactive=run_ctx.interactive,
            prompt=run_ctx.prompt,
            method=method.upper(),
            path=path,
        )

    def banner(self, run_ctx: RunContext) -> None:
        label = (
            f"[{run_ctx.env.name}/{run_ctx.tenant}]" if run_ctx.tenant else f"[{run_ctx.env.name}]"
        )
        say(run_ctx, label)

    @contextmanager
    def open_client(self, run_ctx: RunContext) -> Generator[ApiClient]:
        with self.state.guard(), run_ctx.client_factory() as client:
            run_ctx.redact = client.redact
            yield client

    def send(
        self,
        click_ctx: click.Context,
        run_ctx: RunContext,
        client: ApiClient,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        """Send one request on ``client``, exiting on error, returning parsed JSON."""
        try:
            response = client.request(method, path, params=params, json=json_body)
        except UnsafePathError as exc:
            raise click.UsageError(str(exc)) from None
        except ApiError as exc:
            say(run_ctx, f"error: {exc.message}")
            if exc.body_text.strip():
                say_server(run_ctx, exc.body_text, limit=ERROR_BODY_CHARS)
            click_ctx.exit(exit_code_for(exc.status))
        except httpx.HTTPError as exc:
            say(run_ctx, f"error: response failed: {type(exc).__name__}")
            click_ctx.exit(exit_code_for(0))
        if not is_success(response.status_code):
            print_error(run_ctx, response)
            click_ctx.exit(exit_code_for(response.status_code))
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            say(run_ctx, "error: response is not JSON")
            click_ctx.exit(exit_code_for(response.status_code))

    def call(
        self,
        click_ctx: click.Context,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        yes: bool = False,
        dry_run: bool = False,
        op_confirm: bool = False,
        op_safe: bool = False,
    ) -> Any:
        """One-shot request with dry-run, protected confirmation, banner, and error handling."""
        verb = method.upper()
        mutation = verb not in SAFE_METHODS
        run_ctx = self.run_context()
        if dry_run:
            self.dry_run_line(run_ctx, verb, path, params=params, json_body=json_body)
            return DRY_RUN
        with self.open_client(run_ctx) as client:
            if mutation or op_confirm:
                self.confirm(
                    run_ctx,
                    method=verb,
                    path=path,
                    yes=yes,
                    mutation=mutation,
                    op_confirm=op_confirm,
                    op_safe=op_safe,
                )
            if mutation:
                self.banner(run_ctx)
            return self.send(
                click_ctx, run_ctx, client, verb, path, params=params, json_body=json_body
            )

    def render(
        self,
        click_ctx: click.Context,
        run_ctx: RunContext,
        data: Any,
        *,
        output: str | None = None,
        columns: str | None = None,
        quiet: bool = False,
    ) -> None:
        """Render ``data`` using the engine's standard formatter."""
        values = {"output": output, "columns": columns, "quiet": quiet}
        try:
            render_values(run_ctx, data, values)
        except BrokenPipeError:
            _quiet_stdout()
        except OSError as exc:
            say(run_ctx, f"error: cannot write output: {os_reason(exc)}")
            click_ctx.exit(EXIT_USAGE)
