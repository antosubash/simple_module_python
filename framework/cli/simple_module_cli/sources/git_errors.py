"""One-line reports for failed git calls, without the credentials a URL may carry."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Generator
from contextlib import contextmanager

from simple_module_cli.sources._add_install import _fail
from simple_module_cli.sources.git_source import RefNotFoundError

_SHOWN_REFS = 8


def unknown_ref_message(url: str, exc: RefNotFoundError) -> str:
    def names(values: set[str]) -> str:
        # Newest versions first, compared as numbers, and only a few: a repo can have hundreds.
        ordered = sorted(
            values, key=lambda v: [int(n) for n in re.findall(r"\d+", v)], reverse=True
        )
        extra = f" and {len(ordered) - _SHOWN_REFS} more" if len(ordered) > _SHOWN_REFS else ""
        return ", ".join(ordered[:_SHOWN_REFS]) + extra or "none"

    return (
        f"ref {exc.ref!r} not found in {url} "
        f"(tags: {names(exc.tags)}; branches: {names(exc.branches)})"
    )


def _git_failure_message(exc: subprocess.CalledProcessError) -> str:
    """The subcommand and git's own words; never the command line, which holds the URL."""
    detail = " ".join((exc.stderr or "").split()) or f"exit status {exc.returncode}"
    args = exc.cmd if isinstance(exc.cmd, list) else [exc.cmd]
    subcommand = f" {args[1]}" if len(args) > 1 else ""
    return f"git{subcommand} failed: {detail}"


@contextmanager
def one_line_git_errors(url: str) -> Generator[None]:
    """Turn a git failure into one ``ERROR:`` line and exit 1; ``_fail`` removes credentials."""
    try:
        yield
    except RefNotFoundError as exc:
        raise _fail(unknown_ref_message(url, exc)) from exc
    except subprocess.CalledProcessError as exc:
        raise _fail(_git_failure_message(exc)) from exc
    except FileNotFoundError as exc:
        raise _fail(f"git is not installed or not on PATH ({exc})") from exc
