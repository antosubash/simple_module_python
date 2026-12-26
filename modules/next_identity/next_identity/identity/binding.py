"""Tie the framework's own session to the person signed in at the auth server.

The SDK keeps the sign-in in its own cookie and store. The framework session
still holds per-user state (CSRF token, active organisation), so it is replaced
whenever the person behind the SDK's session changes.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from auth.oidc_common.persistence import upsert_user_cache
from nextidp import Session
from simple_module_db import independent_session
from simple_module_hosting.pipeline.session import sign_in_preserved_keys
from starlette.requests import Request

from next_identity.core.constants import SESSION_BINDING_KEY
from next_identity.models import NextIdentityUser


class IdentityUnavailableError(Exception):
    """The users table could not record who signed in."""


def _marker(issuer: str, client_id: str, subject: str) -> str:
    return hashlib.sha256(json.dumps([issuer, client_id, subject]).encode()).hexdigest()[:32]


def _reset(request: Request, session: dict[str, Any]) -> None:
    kept = {k: session[k] for k in sign_in_preserved_keys(request.app) if k in session}
    session.clear()
    session.update(kept)


def release(request: Request) -> None:
    """The SDK's session is gone: drop the state that belonged to its user."""
    session = request.scope.get("session")
    if session and SESSION_BINDING_KEY in session:
        _reset(request, session)


async def record_user(
    request: Request,
    *,
    issuer: str,
    subject: str,
    email: str | None,
    name: str | None,
    throttle_login: bool = False,
) -> str:
    user_id = await upsert_user_cache(
        request,
        model=NextIdentityUser,
        identity={"issuer": issuer, "subject": subject},
        email=email,
        name=name,
        update_name=bool(name),
        throttle_login=throttle_login,
        session_factory=independent_session,
    )
    if user_id is None:
        # Not "signed out": that would send the browser round the sign-in
        # redirects for as long as the database is unavailable.
        raise IdentityUnavailableError("The signed-in user could not be recorded")
    return user_id


async def bind(request: Request, signed_in: Session, *, issuer: str, client_id: str) -> str:
    """The framework UUID of the signed-in person, opening their framework session if needed."""
    session = request.scope.setdefault("session", {})
    marker = _marker(issuer, client_id, signed_in.user.id)
    bound = session.get(SESSION_BINDING_KEY)
    if isinstance(bound, dict) and bound.get("marker") == marker and bound.get("id"):
        return str(bound["id"])
    user_id = await record_user(
        request,
        issuer=issuer,
        subject=signed_in.user.id,
        email=signed_in.user.email,
        name=signed_in.user.name,
    )
    _reset(request, session)
    session[SESSION_BINDING_KEY] = {"marker": marker, "id": user_id}
    return user_id
