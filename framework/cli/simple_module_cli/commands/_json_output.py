"""Shared JSON output, stdout/stderr isolation, and credential scrubbing for CLI commands.

Kept dependency-free (stdlib only) so ``simple_module_cli`` preserves its
minimal standalone runtime dependency set.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Generator, Iterator
from contextlib import contextmanager, redirect_stdout
from typing import Any

REDACTED = "[Filtered]"
TRUNCATED = "...[truncated]"
MAX_TEXT = 64 * 1024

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
_QUERY_CODE = re.compile(r"((?:^|[?&])code=)[^&#\s]*", re.IGNORECASE)
_HEADER_LINE = re.compile(
    r"(?<![\w\-])(?P<key>(?:proxy-)?authori[sz]ation|(?:set-)?cookie)[ \t]*:[^\r\n]*",
    re.IGNORECASE,
)
_KEY_VALUE = re.compile(
    rf"""(?P<key>(?<![\w.\-])\\?["']?[\w.\-]{{0,64}}(?:{_SENSITIVE_WORDS})[\w.\-]{{0,64}}"""
    r"""\\?["']?[ \t]{0,8}[=:][ \t]{0,8})"""
    rf"""(?!{re.escape(REDACTED)})"""
    r"""(?:(?P<quote>\\?["'])(?:(?!(?P=quote))[^\r\n]){0,4096}"""
    r"""|(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?[^\s&,;"'}\]\\]+)""",
    re.IGNORECASE,
)
_SCHEME_CREDENTIAL = re.compile(
    r"\b(Bearer|Basic|Token|Digest)[ \t]+[A-Za-z0-9._~+/=\-]+", re.IGNORECASE
)
# scheme://user:pass@ (the password may itself hold `@` or `/`) or user@.
_URL_USERINFO = re.compile(
    r"(?P<scheme>\b[a-z][a-z0-9+.\-]{0,30}://)"
    r"(?:[^\s:/@?#]{0,256}:[^\s?#]{0,256}|[^\s/?#@]{1,256})@",
    re.IGNORECASE,
)
_JWT = re.compile(r"(?<![\w\-])eyJ[\w\-]{6,}\.[\w\-]{6,}\.[\w\-]*")
_LONG_TOKEN = re.compile(r"(?<![\w\-])[\w\-]{32,}={0,2}(?![\w\-=])")
_HAS_DIGIT = re.compile(r"\d")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:[_\-][a-z0-9]+)+")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _redact_key_value(match: re.Match[str]) -> str:
    return f"{match['key']}{match['quote'] or ''}{REDACTED}"


def _redact_long_token(match: re.Match[str]) -> str:
    token = match[0]
    if not (_HAS_DIGIT.search(token) and _HAS_LETTER.search(token)):
        return token
    if _IDENTIFIER.fullmatch(token) or _UUID.fullmatch(token):
        return token
    return REDACTED


def scrub_text(text: str) -> str:
    """Redact URL userinfo and secret-looking values from CLI output strings."""
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + TRUNCATED
    text = _URL_USERINFO.sub(rf"\g<scheme>{REDACTED}@", text)
    text = _HEADER_LINE.sub(rf"\g<key>: {REDACTED}", text)
    text = _QUERY_CODE.sub(rf"\g<1>{REDACTED}", text)
    text = _KEY_VALUE.sub(_redact_key_value, text)
    text = _SCHEME_CREDENTIAL.sub(rf"\1 {REDACTED}", text)
    text = _JWT.sub(REDACTED, text)
    return _LONG_TOKEN.sub(_redact_long_token, text)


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


@contextmanager
def redirect_stdout_to_stderr() -> Generator[None]:
    """Route stray prints and stdout-bound logging handlers to stderr.

    Ensures ``--json`` commands emit only a single valid JSON document on stdout
    even when module imports, discovery, or libraries log or print during work.
    """
    original_stdout = sys.stdout
    rebound: list[tuple[logging.StreamHandler[Any], Any]] = []
    for handler in _iter_stream_handlers():
        if handler.stream is original_stdout or handler.stream is sys.__stdout__:
            rebound.append((handler, handler.stream))
            handler.stream = sys.stderr
    try:
        with redirect_stdout(sys.stderr):
            yield
    finally:
        for handler, stream in rebound:
            handler.stream = stream


def emit_json(payload: dict[str, Any]) -> None:
    """Write a single pretty-printed JSON document to stdout."""
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    sys.stdout.flush()
