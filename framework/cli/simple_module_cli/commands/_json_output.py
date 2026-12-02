"""Shared JSON output, stdout/stderr isolation, and credential scrubbing for CLI commands.

Kept dependency-free (stdlib only) so ``simple_module_cli`` preserves its
minimal standalone runtime dependency set.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import sys
import tempfile
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout, suppress
from typing import Any
from urllib.parse import unquote

REDACTED = "[Filtered]"
TRUNCATED = "...[truncated]"
MAX_TEXT = 64 * 1024
_MAX_SCRUB_INPUT = MAX_TEXT * 4

# Substring words: any key containing one is sensitive, case-insensitively.
_SUBSTRING_WORDS = (
    r"passw(?:or)?d|passphrase|pwd|secret|token|authori[sz]ation|cookie|session"
    r"|api[-_]?key|csrf|xsrf|credential|private[-_]?key|signature|dsn|jwt|bearer"
    r"|database[-_]?url|redis[-_]?url"
)
_BOUNDED_WORDS = ("auth", "pass", "otp", "pin", "sid", "sig")


def _bounded(word: str) -> str:
    title, upper = word.capitalize(), word.upper()
    return (
        rf"(?-i:(?:(?<![A-Za-z0-9])(?:{word}|{title})|(?<=[a-z0-9]){title})(?![a-z])"
        rf"|(?<![A-Za-z0-9]){upper}(?![A-Za-z]))"
    )


_SENSITIVE_WORDS = "|".join((_SUBSTRING_WORDS, *map(_bounded, _BOUNDED_WORDS)))
_SENSITIVE_KEY_RE = re.compile(rf"(?:{_SENSITIVE_WORDS})", re.IGNORECASE)
_QUERY_PARAM = re.compile(r"(?P<prefix>[?&])(?P<key>[^=&#\s]+)=(?P<value>[^&#\s]*)")
_HEADER_LINE = re.compile(
    r"(?<![\w\-])(?P<key>(?:proxy-)?authori[sz]ation|(?:set-)?cookie)[ \t]*:[^\r\n]*",
    re.IGNORECASE,
)
_KEY_VALUE = re.compile(
    rf"""(?P<key>(?<![\w.\-])\\?["']?[\w.\-]{{0,64}}(?:{_SENSITIVE_WORDS})[\w.\-]{{0,64}}"""
    r"""\\?["']?[ \t]{0,8}[=:][ \t]{0,8})"""
    rf"""(?!{re.escape(REDACTED)})"""
    r"""(?:(?P<quote>\\?["'])(?:(?!(?P=quote))(?:\\.|[^\r\n\\]))*(?P<end_quote>(?P=quote))?"""
    r"""|(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?[^\s&,;"'}\]\\]+)""",
    re.IGNORECASE,
)
_SCHEME_CREDENTIAL = re.compile(
    r"\b(Bearer|Basic|Token|Digest)[ \t]+[A-Za-z0-9._~+/=\-]+", re.IGNORECASE
)
# scheme://user:pass@ (the password may hold `?`, `#`, or `@`) or user@.
_URL_USERINFO = re.compile(
    r"(?P<scheme>\b[a-z][a-z0-9+.\-]{0,30}://)"
    r"(?:[^\s:/@?#]*:[^\s/]*|[^\s/?#@]+)@",
    re.IGNORECASE,
)
_JWT = re.compile(r"(?<![\w\-])eyJ[\w\-]{6,}\.[\w\-]{6,}\.[\w\-]*")
_LONG_TOKEN = re.compile(r"(?<![\w\-])[\w\-]{32,}={0,2}(?![\w\-=])")
_HAS_DIGIT = re.compile(r"\d")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:[_\-][a-z0-9]+)+")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _redact_query_param(match: re.Match[str]) -> str:
    raw_key = match["key"]
    decoded = unquote(raw_key)
    if decoded.lower() == "code" or _SENSITIVE_KEY_RE.search(decoded):
        return f"{match['prefix']}{raw_key}={REDACTED}"
    return match[0]


def _redact_key_value(match: re.Match[str]) -> str:
    return f"{match['key']}{match['quote'] or ''}{REDACTED}{match['end_quote'] or ''}"


def _redact_long_token(match: re.Match[str]) -> str:
    token = match[0]
    if not (_HAS_DIGIT.search(token) and _HAS_LETTER.search(token)):
        return token
    if _IDENTIFIER.fullmatch(token) or _UUID.fullmatch(token):
        return token
    return REDACTED


def _scrub_patterns(text: str) -> str:
    text = _URL_USERINFO.sub(rf"\g<scheme>{REDACTED}@", text)
    text = _HEADER_LINE.sub(rf"\g<key>: {REDACTED}", text)
    text = _QUERY_PARAM.sub(_redact_query_param, text)
    text = _KEY_VALUE.sub(_redact_key_value, text)
    text = _SCHEME_CREDENTIAL.sub(rf"\1 {REDACTED}", text)
    text = _JWT.sub(REDACTED, text)
    return _LONG_TOKEN.sub(_redact_long_token, text)


def _trim_incomplete_tail(text: str) -> str:
    """Drop an incomplete trailing token/URL when pre-slicing oversized inputs."""
    if not text or text[-1].isspace():
        return text
    idx = len(text) - 1
    while idx >= 0 and not text[idx].isspace():
        idx -= 1
    return text[: idx + 1]


def scrub_text(text: str) -> str:
    """Redact URL userinfo and secret-looking values from CLI output strings."""
    oversized = len(text) > _MAX_SCRUB_INPUT
    if oversized:
        text = _trim_incomplete_tail(text[:_MAX_SCRUB_INPUT])
    scrubbed = _scrub_patterns(text)
    if oversized or len(scrubbed) > MAX_TEXT:
        return scrubbed[:MAX_TEXT] + TRUNCATED
    return scrubbed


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
        if self._buf:
            self._target.write(scrub_text(self._buf))
            self._buf = ""
        self._target.flush()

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


def _drain_captured_fd(capture: Any, sink: _ScrubbingStream) -> None:
    capture.seek(0)
    while True:
        chunk = capture.read(65536)
        if not chunk:
            break
        sink.write(chunk.decode("utf-8", errors="replace"))
    sink.flush()


@contextmanager
def redirect_stdout_to_stderr() -> Generator[None]:
    """Route stray prints, fd-1 writes, and logging handlers to scrubbed stderr.

    Ensures ``--json`` commands emit only a single valid JSON document on stdout
    even when module imports, discovery, or libraries log or print during work.
    """
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    scrubbing_stderr = _ScrubbingStream(original_stderr)
    rebound: list[tuple[logging.StreamHandler[Any], Any]] = []
    targets = {id(original_stdout), id(sys.__stdout__), id(original_stderr), id(sys.__stderr__)}
    for handler in _iter_stream_handlers():
        if id(handler.stream) in targets:
            rebound.append((handler, handler.stream))
            handler.stream = scrubbing_stderr

    saved_stdout_fd: int | None = None
    stdout_fd: int | None = None
    fd_capture: Any = None
    with ExitStack() as stack:
        try:
            out_fd = original_stdout.fileno()
            err_fd = original_stderr.fileno()
            if out_fd != err_fd:
                original_stdout.flush()
                original_stderr.flush()
                fd_capture = stack.enter_context(tempfile.TemporaryFile(mode="w+b"))
                saved_stdout_fd = os.dup(out_fd)
                stdout_fd = out_fd
                os.dup2(fd_capture.fileno(), out_fd)
        except (AttributeError, OSError, io.UnsupportedOperation):
            fd_capture = None
            saved_stdout_fd = None
            stdout_fd = None

        try:
            with redirect_stdout(scrubbing_stderr), redirect_stderr(scrubbing_stderr):
                yield
        finally:
            scrubbing_stderr.flush()
            for handler, stream in rebound:
                handler.stream = stream
            if saved_stdout_fd is not None and stdout_fd is not None:
                with suppress(Exception):
                    original_stdout.flush()
                try:
                    os.dup2(saved_stdout_fd, stdout_fd)
                finally:
                    os.close(saved_stdout_fd)
            if fd_capture is not None:
                _drain_captured_fd(fd_capture, scrubbing_stderr)


def emit_json(payload: dict[str, Any]) -> None:
    """Write a single pretty-printed JSON document to stdout."""
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    sys.stdout.flush()
