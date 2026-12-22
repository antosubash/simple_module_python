"""LocaleMiddleware — resolve active locale from cookie / Accept-Language / default."""

from __future__ import annotations

import math
from collections.abc import Sequence

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

COOKIE_NAME = "locale"


def _negotiate(accept_language: str, supported: Sequence[str]) -> str | None:
    """Parse Accept-Language and return the highest-q supported locale.

    Matches either exact tag or primary prefix (``es-MX`` -> ``es``).
    """
    # Hard cap to blunt adversarial Accept-Language: a,a,a,... spam.
    # Real browsers send <10 tags; 20 is comfortably above that.
    parts = accept_language.split(",", 20)
    candidates: list[tuple[float, str]] = []
    for part in parts[:20]:
        part = part.strip()
        if not part:
            continue
        tag, *params = (piece.strip() for piece in part.split(";"))
        tag = tag.lower()
        q = 1.0
        for param in params:
            name, _, value = param.partition("=")
            if name.strip().lower() != "q":
                continue
            try:
                q = float(value.strip())
            except ValueError:
                q = 1.0
            break
        # q=0 (or negative) means "not acceptable" (RFC 9110 §12.4.2); nan is
        # no weight at all. Weights above 1 are out of range, so they count
        # as 1 and cannot outrank an unweighted tag.
        if math.isnan(q) or q <= 0:
            continue
        candidates.append((min(q, 1.0), tag))

    # Sort by q descending, stable.
    candidates.sort(key=lambda pair: -pair[0])

    supported_lower = {loc.lower(): loc for loc in supported}
    for _, tag in candidates:
        if tag in supported_lower:
            return supported_lower[tag]
        primary = tag.split("-", 1)[0]
        if primary in supported_lower:
            return supported_lower[primary]
    return None


def resolve_locale(
    request: Request,
    *,
    supported: Sequence[str],
    default_locale: str,
    cookie_name: str = COOKIE_NAME,
) -> str:
    """The visitor's locale: cookie, then ``Accept-Language``, then the default."""
    cookie = request.cookies.get(cookie_name)
    if cookie and cookie in supported:
        return cookie
    accept = Headers(scope=request.scope).get("accept-language")
    return (accept and _negotiate(accept, supported)) or default_locale


class LocaleMiddleware:
    """Set ``request.state.locale`` based on cookie, Accept-Language, and default.

    Resolution order:

    1. Cookie named ``cookie_name``, validated against ``supported_locales``.
    2. ``Accept-Language`` header, negotiated against supported_locales via
       longest-prefix match (``es-MX`` matches supported ``es``).
    3. ``default_locale``.

    Runs as a pure ASGI middleware (no BaseHTTPMiddleware) to match the rest
    of the framework's middleware stack.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        supported_locales: list[str],
        default_locale: str,
        cookie_name: str = COOKIE_NAME,
    ) -> None:
        self.app = app
        self.supported = list(supported_locales)
        self.default_locale = default_locale
        self.cookie_name = cookie_name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        request.state.locale = resolve_locale(
            request,
            supported=self.supported,
            default_locale=self.default_locale,
            cookie_name=self.cookie_name,
        )
        await self.app(scope, receive, send)
