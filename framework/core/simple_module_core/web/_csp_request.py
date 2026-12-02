"""Per-response Content-Security-Policy source helpers stored on ``request.state``."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from starlette.requests import Request

_CSP_TOKEN_RE = re.compile(r"[^ \t\n\r\f]+")


def parse_csp_policy(policy: str) -> tuple[dict[str, list[str]], list[str]]:
    """Parse one serialized CSP into ``(directives, order)`` per CSP3 §2.2.1."""
    directives: dict[str, list[str]] = {}
    order: list[str] = []
    for clause in policy.split(";"):
        if not clause.isascii():
            continue
        tokens = _CSP_TOKEN_RE.findall(clause)
        if not tokens:
            continue
        directive = tokens[0].lower()
        if directive in directives:
            continue
        directives[directive] = tokens[1:]
        order.append(directive)
    return directives, order


class _KwRequestCspProvider(Protocol):
    def __call__(self, app: Any, *, request: Request) -> Iterable[tuple[str, str]]: ...


CspProvider = (
    Callable[[Any], Iterable[tuple[str, str]]]
    | Callable[[Any, "Request"], Iterable[tuple[str, str]]]
    | _KwRequestCspProvider
)
"""``fn(app)``, ``fn(app, request)``, or ``fn(app, *, request)`` evaluated per response."""

REQUEST_CSP_SOURCES_STATE_KEY = "_sm_csp_sources"
"""Key on ``request.state`` storing per-response ``(directive, source)`` pairs."""


def append_request_csp_sources(
    request: Request,
    sources: Iterable[tuple[str, str]],
    check: Callable[[str, str], str],
) -> None:
    validated = [(directive, check(directive, source)) for directive, source in sources]
    if not validated:
        return
    bucket: list[tuple[str, str]] | None = getattr(
        request.state, REQUEST_CSP_SOURCES_STATE_KEY, None
    )
    if bucket is None:
        bucket = []
        setattr(request.state, REQUEST_CSP_SOURCES_STATE_KEY, bucket)
    for pair in validated:
        if pair not in bucket:
            bucket.append(pair)


def get_csp_sources(request: Request) -> tuple[tuple[str, str], ...]:
    """Return the per-response CSP ``(directive, source)`` pairs added so far."""
    bucket: list[tuple[str, str]] | None = getattr(
        request.state, REQUEST_CSP_SOURCES_STATE_KEY, None
    )
    return tuple(bucket) if bucket else ()
