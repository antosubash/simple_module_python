"""Send the cookies a session refresh produced while the request was being authenticated."""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from next_identity.core.constants import PENDING_COOKIES_KEY


class SessionCookieMiddleware:
    """Wraps ``AuthMiddleware``, whose provider hook sees the request but not the response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        pending: list[str] = []
        scope.setdefault("state", {})[PENDING_COOKIES_KEY] = pending

        async def send_with_cookies(message: Message) -> None:
            if message["type"] == "http.response.start" and pending:
                headers = MutableHeaders(scope=message)
                for cookie in pending:
                    headers.append("set-cookie", cookie)
                # A shared cache must never hand this response to someone else.
                headers["cache-control"] = "private, no-store"
            await send(message)

        await self.app(scope, receive, send_with_cookies)
