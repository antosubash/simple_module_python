"""Sign-in and signed-out pages, and sign-out."""

from __future__ import annotations

from auth.contracts.events import session_logout_event
from fastapi import APIRouter, Depends, Request
from nextidp.errors import SIGN_IN_ERROR_CODES
from simple_module_hosting.auth.api_equivalent import EXEMPT_LOGOUT, api_exempt
from simple_module_hosting.auth.auth_policy import login_redirect_url
from simple_module_hosting.auth.csrf import require_browser_origin
from simple_module_hosting.frontend.inertia_deps import InertiaDep, is_inertia_request
from simple_module_inertia.protocol.response import location
from starlette.background import BackgroundTask
from starlette.responses import RedirectResponse

from next_identity.core.constants import (
    _PAGE_LOGGED_OUT,
    _PAGE_LOGIN,
    PROVIDER_NAME,
    SDK_LOGOUT_PATH,
)
from next_identity.identity.sessions import no_refresh_running
from next_identity.web.adapter import ask, require_idp, to_page_response

router = APIRouter(tags=["next-identity-views"])


def _signed_in(request: Request) -> bool:
    return getattr(request.state, "user", None) is not None


@router.get("/login")
async def login_page(request: Request, inertia: InertiaDep):
    # Browser Back onto a spent callback lands here with an error; someone who
    # is signed in goes on into the app instead.
    if _signed_in(request):
        return RedirectResponse(login_redirect_url(request.app, PROVIDER_NAME), 303)
    error = request.query_params.get("error")
    return await inertia.render(
        _PAGE_LOGIN, {"error": error if error in SIGN_IN_ERROR_CODES else None}
    )


@router.get("/logged-out")
async def logged_out_page(request: Request, inertia: InertiaDep):
    if _signed_in(request):
        return RedirectResponse(login_redirect_url(request.app, PROVIDER_NAME), 303)
    return await inertia.render(_PAGE_LOGGED_OUT)


@router.post(
    "/logout",
    dependencies=[Depends(require_browser_origin), Depends(api_exempt(EXEMPT_LOGOUT))],
)
async def logout(request: Request):
    user = getattr(request.state, "user", None)
    event = session_logout_event(user, local_account=False)
    idp = require_idp(request)
    # Revokes the refresh token and deletes the stored session.
    async with no_refresh_running(request, idp):
        answer = to_page_response(await ask(request, idp, SDK_LOGOUT_PATH))
    request.session.clear()
    if is_inertia_request(request.scope):
        # The auth server is another origin: leave the Inertia transport.
        page = location(answer.headers["location"])
        for cookie in answer.headers.getlist("set-cookie"):
            page.headers.append("set-cookie", cookie)
        answer = page
    if event is not None:
        answer.background = BackgroundTask(request.app.state.sm.event_bus.publish, event)
    return answer
