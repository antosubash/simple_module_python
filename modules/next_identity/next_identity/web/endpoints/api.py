"""The SDK's browser and back-channel routes."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Request
from simple_module_core.web.redirect_safety import SESSION_NEXT_KEY, safe_next_or_none
from simple_module_hosting.auth.auth_policy import login_redirect_url

from next_identity.core.constants import (
    AUTH_BACKCHANNEL_LOGOUT_PATH,
    AUTH_CALLBACK_PATH,
    AUTH_LOGIN_PATH,
    PROVIDER_NAME,
)
from next_identity.web.adapter import ask, require_idp, to_page_response, to_response

router = APIRouter(prefix="/auth", tags=["next-identity-auth"])

# What a sign-in link may pass on; the SDK validates each value. Not
# ``login_hint`` or ``organization``: on a public link they could route a victim
# through an attacker's company sign-in, into the attacker's account.
_SIGN_IN_OPTIONS = ("prompt", "ui_locales")


@router.get("/login", name="next_identity_auth_login")
async def start_sign_in(request: Request):
    query = {k: request.query_params[k] for k in _SIGN_IN_OPTIONS if k in request.query_params}
    query["returnTo"] = safe_next_or_none(
        request.session.pop(SESSION_NEXT_KEY, None)
    ) or login_redirect_url(request.app, PROVIDER_NAME)
    idp = require_idp(request)
    return to_page_response(await ask(request, idp, AUTH_LOGIN_PATH, query=urlencode(query)))


@router.get("/callback", name="next_identity_auth_callback")
async def finish_sign_in(request: Request):
    idp = require_idp(request)
    return to_page_response(await ask(request, idp, AUTH_CALLBACK_PATH, query=request.url.query))


@router.post("/backchannel-logout", name="next_identity_backchannel_logout")
async def backchannel_logout(request: Request):
    """Called by the auth server: its signed logout token is the proof, not a CSRF token."""
    return to_response(await ask(request, require_idp(request), AUTH_BACKCHANNEL_LOGOUT_PATH))
