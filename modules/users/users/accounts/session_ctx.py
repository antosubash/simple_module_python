"""Browser-session ``UserContext`` cache key and invalidation helper."""

from __future__ import annotations

import uuid as uuid_mod

from starlette.requests import Request

from users.core.constants import SESSION_USER_ID_KEY

SESSION_USER_CTX_KEY = "user_ctx"


def invalidate_session_user_ctx(
    request: Request, user_id: uuid_mod.UUID | str | None = None
) -> None:
    """Drop the cached ``UserContext`` in the current browser session.

    When *user_id* is given, only clears the cache if the session belongs to
    that user (so an admin editing another account leaves their own session
    cache intact). Safe to call on bearer-only requests with no session.
    """
    session = request.scope.get("session")
    if isinstance(session, dict) and (
        user_id is None or str(session.get(SESSION_USER_ID_KEY, "")) == str(user_id)
    ):
        session.pop(SESSION_USER_CTX_KEY, None)


__all__ = ["SESSION_USER_CTX_KEY", "invalidate_session_user_ctx"]
