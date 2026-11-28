"""Read-only enforcement for the shared demo accounts.

A demo account is a *published* credential: the sign-in page hands it to
whoever asks, and the admin one carries the whole admin surface. Without this
guard, hosting a showcase instance means publishing write access to the
settings editor, the user table and maintenance mode — so ``demo_read_only``
defaults to on and this is what implements it. It covers both accounts: one
toggle, because "the demo is read-only" is a property of the instance rather
than of whichever button the visitor pressed.

Why a middleware and not a dependency: the point is to cover every route in
every installed module, including ones written before demo mode existed. A
dependency covers only the routes that remember to declare it.

Two layers cover different lifetimes. The middleware runs before Auth and
checks the decoded session's demo stamp or user id, including an expired
identity whose demo stamp remains. The registered principal guard runs after
Auth has resolved any credential source, covering session cookies, bearer
access tokens and personal API tokens by the resolved identity. Both layers
use the same allowed routes and refusal response. Token login and refresh
also check the account before minting non-session credentials.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from simple_module_hosting.frontend.inertia_deps import is_inertia_request
from simple_module_hosting.pipeline.redirects import safe_referer_or_root
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Receive, Scope, Send

from users.core.constants import SESSION_USER_ID_KEY
from users.demo import SESSION_DEMO_KEY

if TYPE_CHECKING:
    from fastapi import FastAPI

#: The error body the frontend matches on to show "this is a read-only demo".
DEMO_READ_ONLY_DETAIL = "DEMO_READ_ONLY"

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

#: Writes a demo visitor must keep: leaving is not a mutation of the instance,
#: and a demo you cannot sign out of is a demo you cannot show twice. The
#: sign-in routes are here so switching between the two demo accounts works
#: without signing out first — that comparison is the point of having two.
#:
#: ``/api/users/auth/login`` is here for the same reason in reverse: signing in
#: as yourself is how you *stop* being the demo, and it takes real credentials
#: (still rate-limited) rather than mutating anything. Refusing it stranded a
#: visitor whose demo session had lapsed — the stamp outlives the identity —
#: with no reachable way back in. ``/auth/token`` is deliberately *not* here:
#: minting a bearer token is what a read-only demo must not be able to do.
_ALLOWED_PATHS = frozenset({"/users/logout", "/api/users/auth/logout", "/api/users/auth/login"})

#: Prefix form of the same, for the per-role demo sign-in routes.
_ALLOWED_PREFIXES = ("/api/users/auth/demo/",)


def _write_is_allowed(scope: Scope) -> bool:
    method = scope.get("method", "GET")
    if method in _SAFE_METHODS:
        return True
    route_path = get_route_path(scope)
    if route_path in _ALLOWED_PATHS or route_path.startswith(_ALLOWED_PREFIXES):
        return True
    app = scope.get("app")
    state = getattr(getattr(app, "state", None), "users", None)
    allowlist = getattr(state, "demo_write_allowlist", None)
    return allowlist is not None and allowlist.matches_route(method, route_path)


def is_read_only_demo(app: FastAPI, user_id: str | UUID) -> bool:
    """Check a resolved account against live demo settings, independent of cookies."""
    state = app.state.users
    return state.settings.demo_read_only and any(
        str(user_id) == str(known) for known in state.demo_user_ids
    )


async def demo_principal_refusal(request: Request) -> Response | None:
    """Auth's post-resolution guard, including fallback principal resolvers."""
    if _write_is_allowed(request.scope):
        return None
    if not is_read_only_demo(request.app, request.state.user.id):
        return None
    allowlist = getattr(getattr(request.app.state, "users", None), "demo_write_allowlist", None)
    if allowlist is not None and await allowlist.allows_principal(request, request.state.user):
        return None
    return _refusal(request.scope)


def is_demo_session(scope: Scope, demo_user_ids) -> bool:
    """Whether this request carries one of the demo accounts' sessions."""
    session = scope.get("session") or {}
    if session.get(SESSION_DEMO_KEY):
        return True
    if not demo_user_ids:
        return False
    signed_in = str(session.get(SESSION_USER_ID_KEY) or "")
    return bool(signed_in) and any(signed_in == str(known) for known in demo_user_ids)


def _refusal(scope: Scope) -> Response:
    """The response a blocked write gets.

    Inertia rejects a non-Inertia response by throwing up a modal with the raw
    body in it, which on a showcase instance reads as a crash. The protocol's
    own escape hatch is a 409 carrying ``X-Inertia-Location``: the client does
    a hard visit to that URL instead. Sending it back where it came from means
    the page simply re-renders unchanged, and the standing demo banner is what
    explains why. Plain ``fetch`` callers — which is how most of this app
    writes — get the 403 and can show the reason inline.
    """
    if is_inertia_request(scope):
        return Response(
            status_code=409,
            headers={"X-Inertia-Location": safe_referer_or_root(Request(scope))},
        )
    return JSONResponse({"detail": DEMO_READ_ONLY_DETAIL}, status_code=403)


class DemoReadOnlyMiddleware:
    """Refuse unsafe HTTP methods from either shared demo session."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or _write_is_allowed(scope):
            await self.app(scope, receive, send)
            return

        state = getattr(scope["app"].state, "users", None)
        settings = getattr(state, "settings", None)
        # ``demo_read_only`` is live-editable, so it is read per request rather
        # than captured at construction.
        #
        # ``demo_mode`` is deliberately *not* consulted. It governs whether the
        # instance still *offers* the demo, not what an already-minted demo
        # session is: an operator ending the showcase by switching it off would
        # otherwise promote every live demo cookie from read-only to a writable
        # superuser, which is the opposite of what they asked for. Sessions are
        # recognised by the stamp they carry, so an install that never hosted a
        # demo still pays nothing beyond one dict lookup on unsafe methods.
        if settings is None or not getattr(settings, "demo_read_only", True):
            await self.app(scope, receive, send)
            return

        if not is_demo_session(scope, getattr(state, "demo_user_ids", ())):
            await self.app(scope, receive, send)
            return

        # When resource/principal predicates are registered, defer refusal to
        # ``demo_principal_refusal`` so the predicate receives the resolved principal.
        allowlist = getattr(state, "demo_write_allowlist", None)
        if allowlist is not None and allowlist.has_predicates:
            await self.app(scope, receive, send)
            return

        await _refusal(scope)(scope, receive, send)
