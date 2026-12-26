"""Read the browser's sign-in, refreshing it under a cross-process lease.

The auth server rotates refresh tokens and revokes the whole family when a
spent one is used again. The SDK shares a refresh within one process only, so
two workers refreshing together would sign the user out.
"""

from __future__ import annotations

import hashlib
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from auth.core.constants import REFRESH_RETRY_AFTER_SECONDS
from nextidp import Session
from nextidp.aio import Idp
from simple_module_core.runtime.leases import lease
from starlette.requests import Request

from next_identity.core.constants import PENDING_COOKIES_KEY, SESSION_REFRESH_RETRY_AT_KEY

logger = logging.getLogger(__name__)
_REFRESH_BEFORE_SECONDS = 60
# Above the slowest refresh: one token request and two retried reads.
_LEASE_TTL_SECONDS = 45
_WAIT_SECONDS = 3


@dataclass(frozen=True, slots=True)
class Current:
    """``session`` is usable now. ``ended`` means there is none, not merely unreachable."""

    session: Session | None
    ended: bool = False


def cookie_header(request: Request) -> str:
    """Every Cookie header in one: HTTP/2 clients may split it."""
    return "; ".join(request.headers.getlist("cookie"))


def _expires_within(session: Session, seconds: float) -> bool:
    return session.access_token_expires_at <= time.time() + seconds


async def current_session(request: Request, idp: Idp) -> Current:
    session = await idp.get_session(cookie_header(request))
    if session is None or not session.user.id:
        return Current(None, ended=True)
    if str(session.claims.get("iss", "")).rstrip("/") != idp.config.issuer:
        # Opened before the app was pointed at another auth server.
        return Current(None, ended=True)
    if _expires_within(session, _REFRESH_BEFORE_SECONDS):
        if session.can_refresh:
            refreshed = await _refresh(request, idp, session)
            if refreshed.ended:
                return refreshed
            session = refreshed.session or session
        # The SDK hands an expired session back when the server can't be
        # reached; nothing vouches for it any more, so it doesn't count.
        if _expires_within(session, 0):
            return Current(None, ended=not session.can_refresh)
    return Current(session)


def _lease(session: Session, *, wait: float):
    # Every request that read this token generation contends for the same lease.
    generation = hashlib.sha256(session.access_token.encode()).hexdigest()
    return lease(f"next-identity-refresh:{generation}", ttl=_LEASE_TTL_SECONDS, wait=wait)


@asynccontextmanager
async def no_refresh_running(request: Request, idp: Idp):
    """Wait out a renewal of this session, so sign-out sees and revokes its new tokens.

    Otherwise a renewal finishing after sign-out would store the session again.
    """
    session = await idp.get_session(cookie_header(request))
    held = _lease(session, wait=_LEASE_TTL_SECONDS) if session is not None else None
    acquired = False
    if held is not None:
        try:
            acquired = await held.acquire()
        except Exception as exc:
            logger.warning("Sign-out went ahead without the lease (%s)", type(exc).__name__)
    try:
        yield
    finally:
        if held is not None and acquired:
            await held.release()


async def _refresh(request: Request, idp: Idp, stale: Session) -> Current:
    # Not ``or {}``: an empty session is falsy, and the cooldown must be saved in it.
    state = request.scope.get("session")
    if state is None:
        state = {}
    retry_at = state.get(SESSION_REFRESH_RETRY_AT_KEY)
    if type(retry_at) is int and retry_at > time.time():
        return Current(stale)
    held = _lease(stale, wait=_WAIT_SECONDS)
    try:
        # A token that still works needn't wait for the request renewing it.
        if not await held.acquire(blocking=_expires_within(stale, 0)):
            return Current(stale)
        try:
            # Re-reads the store, so a waiter finds the new tokens and sends nothing.
            refreshed = await idp.refresh_if_needed(
                cookie_header(request), leeway=_REFRESH_BEFORE_SECONDS
            )
        finally:
            await held.release()
    except Exception as exc:
        # The class only: the text may carry SQL parameters.
        logger.warning("Session refresh failed (%s)", type(exc).__name__)
        state[SESSION_REFRESH_RETRY_AT_KEY] = int(time.time()) + REFRESH_RETRY_AFTER_SECONDS
        return Current(stale)
    queue = request.scope.setdefault("state", {}).setdefault(PENDING_COOKIES_KEY, [])
    queue.extend(refreshed.set_cookies)
    if refreshed.session is None:
        return Current(None, ended=True)
    if refreshed.session.access_token == stale.access_token:
        state[SESSION_REFRESH_RETRY_AT_KEY] = int(time.time()) + REFRESH_RETRY_AFTER_SECONDS
    else:
        state.pop(SESSION_REFRESH_RETRY_AT_KEY, None)
    return Current(refreshed.session)
