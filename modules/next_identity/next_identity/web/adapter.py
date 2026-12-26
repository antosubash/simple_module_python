"""Hand a request to the SDK and turn its answer into this app's response."""

from __future__ import annotations

from fastapi import HTTPException, Request
from nextidp import WebRequest, WebResponse
from nextidp.aio import Idp
from starlette.responses import Response

from next_identity.core.constants import PENDING_COOKIES_KEY
from next_identity.identity.sessions import cookie_header


def require_idp(request: Request) -> Idp:
    idp = request.app.state.next_identity.sign_in(request.app)
    if idp is None:
        raise HTTPException(status_code=503, detail="Sign-in is not configured")
    return idp


async def ask(request: Request, idp: Idp, path: str, *, query: str = "") -> WebResponse:
    """Run one of the SDK's routes for this request."""
    headers = dict(request.headers)
    headers["cookie"] = cookie_header(request)
    # The configured origin, never the Host header.
    url = f"{idp.config.app_url}{path}" + (f"?{query}" if query else "")
    answer = await idp.handle(WebRequest(request.method, url, headers, await request.body()))
    # A refresh made while authenticating this request concerns the session the
    # SDK just replaced or ended: its cookie must not overwrite the new one.
    getattr(request.state, PENDING_COOKIES_KEY, []).clear()
    return answer


def to_response(answer: WebResponse) -> Response:
    response = Response(answer.body, status_code=answer.status)
    for name, value in answer.headers:
        response.headers.append(name, value)
    return response


def to_page_response(answer: WebResponse) -> Response:
    """Like :func:`to_response`, but a refusal becomes the app's error page."""
    if answer.status >= 400:
        raise HTTPException(status_code=answer.status, detail=answer.body.decode() or None)
    return to_response(answer)
