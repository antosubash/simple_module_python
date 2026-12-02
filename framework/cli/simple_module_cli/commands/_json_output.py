"""Shared JSON output and stdout/stderr isolation for CLI commands.

Kept dependency-free (stdlib only) so ``simple_module_cli`` preserves its
minimal standalone runtime dependency set.
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import tempfile
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout, suppress
from typing import Any

from simple_module_cli.commands._scrub import (
    _MAX_SCRUB_INPUT,
    MAX_TEXT,
    REDACTED,
    TRUNCATED,
    _scrub_patterns,
    _trim_incomplete_tail,
    scrub_text,
)

__all__ = [
    "MAX_TEXT",
    "REDACTED",
    "TRUNCATED",
    "emit_json",
    "redirect_stdout_to_stderr",
    "scrub_text",
]


class _ScrubbingStream:
    """Bounded, line-buffered stream wrapper that scrubs credentials before writing."""

    def __init__(self, target: Any, *, max_line: int = _MAX_SCRUB_INPUT) -> None:
        self._target = target
        self._max_line = max_line
        self._buf = ""
        self._discarding = False

    def _emit_oversized(self) -> None:
        safe = _scrub_patterns(_trim_incomplete_tail(self._buf[: self._max_line]))
        self._target.write(safe[:MAX_TEXT] + TRUNCATED + "\n")
        self._buf = ""
        self._discarding = True

    def write(self, s: str) -> int:
        if not s:
            return 0
        pos = 0
        length = len(s)
        while pos < length:
            if self._discarding:
                nl = s.find("\n", pos)
                if nl == -1:
                    return length
                self._discarding = False
                pos = nl + 1
                continue
            nl = s.find("\n", pos)
            if nl != -1:
                segment = s[pos : nl + 1]
                pos = nl + 1
                if len(self._buf) + len(segment) > self._max_line:
                    self._buf += segment[: self._max_line - len(self._buf)]
                    self._emit_oversized()
                    self._discarding = False
                else:
                    self._target.write(scrub_text(self._buf + segment))
                    self._buf = ""
            else:
                remaining = s[pos:]
                if len(self._buf) + len(remaining) > self._max_line:
                    self._buf += remaining[: self._max_line - len(self._buf)]
                    self._emit_oversized()
                else:
                    self._buf += remaining
                break
        return length

    def flush(self) -> None:
        """Flush target without emitting incomplete buffered lines (prevents split leaks)."""
        self._target.flush()

    def finalize(self) -> None:
        """Scrub and flush any remaining unterminated line at capture end."""
        if self._buf:
            self._target.write(scrub_text(self._buf))
            self._buf = ""
        self._target.flush()

    def isatty(self) -> bool:
        return False


class _FdTextWriter:
    """Unbuffered UTF-8 text writer targeting a captured file descriptor."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    def write(self, s: str) -> int:
        if s:
            os.write(self._fd, s.encode("utf-8", errors="replace"))
        return len(s)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _iter_stream_handlers() -> Iterator[logging.StreamHandler[Any]]:
    loggers: list[logging.Logger] = [logging.getLogger()]
    for candidate in logging.root.manager.loggerDict.values():
        if isinstance(candidate, logging.Logger):
            loggers.append(candidate)
    seen: set[int] = set()
    for logger in loggers:
        for handler in logger.handlers:
            if isinstance(handler, logging.StreamHandler) and id(handler) not in seen:
                seen.add(id(handler))
                yield handler


def _restore_handlers(rebound: list[tuple[logging.StreamHandler[Any], Any]]) -> None:
    for handler, stream in rebound:
        handler.stream = stream


def _restore_fd(fd: int, saved_fd: int, stream: Any) -> None:
    with suppress(Exception):
        stream.flush()
    try:
        os.dup2(saved_fd, fd)
    finally:
        os.close(saved_fd)


def _drain_and_finalize(capture: Any | None, sink: _ScrubbingStream) -> None:
    if capture is not None:
        capture.seek(0)
        while True:
            chunk = capture.read(65536)
            if not chunk:
                break
            sink.write(chunk.decode("utf-8", errors="replace"))
    sink.finalize()


@contextmanager
def redirect_stdout_to_stderr() -> Generator[None]:
    """Route stray prints, fd-1/fd-2 writes, and logging handlers to scrubbed stderr."""
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    scrubbing_stderr = _ScrubbingStream(original_stderr)
    rebound: list[tuple[logging.StreamHandler[Any], Any]] = []
    targets = {id(original_stdout), id(sys.__stdout__), id(original_stderr), id(sys.__stderr__)}

    with ExitStack() as stack:
        active_sink: Any = scrubbing_stderr
        with suppress(AttributeError, OSError, io.UnsupportedOperation):
            out_fd = original_stdout.fileno()
            err_fd = original_stderr.fileno()
            if out_fd != err_fd:
                original_stdout.flush()
                original_stderr.flush()
                fd_capture = stack.enter_context(tempfile.TemporaryFile(mode="w+b"))
                saved_out = os.dup(out_fd)
                try:
                    saved_err = os.dup(err_fd)
                except OSError:
                    os.close(saved_out)
                    raise
                stack.callback(_drain_and_finalize, fd_capture, scrubbing_stderr)
                stack.callback(_restore_fd, err_fd, saved_err, original_stderr)
                stack.callback(_restore_fd, out_fd, saved_out, original_stdout)
                os.dup2(fd_capture.fileno(), out_fd)
                os.dup2(fd_capture.fileno(), err_fd)
                # Share the captured fd unbuffered in UTF-8 so raw and Python writes stay ordered.
                active_sink = _FdTextWriter(err_fd)
        if active_sink is scrubbing_stderr:
            stack.callback(scrubbing_stderr.finalize)

        for handler in _iter_stream_handlers():
            if id(handler.stream) in targets:
                rebound.append((handler, handler.stream))
                handler.stream = active_sink
        stack.callback(_restore_handlers, rebound)
        with redirect_stdout(active_sink), redirect_stderr(active_sink):
            yield


def emit_json(payload: dict[str, Any]) -> None:
    """Write a single pretty-printed JSON document to stdout."""
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    sys.stdout.flush()
