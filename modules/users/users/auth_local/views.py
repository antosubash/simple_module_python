"""Inertia view routes for local-credential auth (login/register/reset/verify/profile)."""

from __future__ import annotations

import uuid
from ipaddress import IPv6Address, ip_address

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from simple_module_core.web.redirect_safety import SESSION_NEXT_KEY, safe_next_or_none
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.api_equivalent import EXEMPT_LOGOUT, api_exempt
from simple_module_hosting.auth.auth_policy import login_redirect_url
from simple_module_hosting.auth.csrf import get_csrf_token
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse, always
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse

from users.accounts.manager import UserManager, get_user_manager
from users.auth_local.browser_guard import require_browser_origin
from users.auth_local.browser_sessions import end_browser_session
from users.auth_local.token_preview import decode_verify_token, preview_reset
from users.contracts.schemas import UserRead
from users.core.bootstrap import resolve_bootstrap_credentials
from users.demo import resolve_demo_accounts
from users.invites.preview import preview_invite
from users.mailer import mailer_delivers
from users.models import User
from users.oauth.errors import OAUTH_ERROR_CODES

router = APIRouter()

# (label, email-key, password-key) for the dev-quick-login buttons, in the
# order they should appear on the page.
_DEV_ACCOUNT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("Admin", "bootstrap_email", "bootstrap_password"),
    ("User", "bootstrap_user_email", "bootstrap_user_password"),
)

_PAGE_LOGIN = "Users/Login"
_PAGE_REGISTER = "Users/Register"
_PAGE_FORGOT_PASSWORD = "Users/ForgotPassword"
_PAGE_RESET_PASSWORD = "Users/ResetPassword"
_PAGE_VERIFY_EMAIL = "Users/VerifyEmail"
_PAGE_ACCEPT_INVITE = "Users/AcceptInvite"
_PAGE_PROFILE = "Users/Profile"

_SECONDS_PER_MINUTE = 60
_SECONDS_PER_DAY = 60 * 60 * 24


def _mailer_delivers(request: Request) -> bool:
    """Drives the amber "the link is in the server log" callout."""
    return mailer_delivers(getattr(getattr(request.app.state, "users", None), "mailer", None))


def _is_direct_loopback(request: Request) -> bool:
    # Forwarding headers disqualify requests even after client-address rewriting.
    if request.client is None or any(
        name in {"forwarded", "x-real-ip"} or name.startswith("x-forwarded-")
        for name in request.headers
    ):
        return False
    try:
        address = ip_address(request.client.host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


@router.get("/login", response_model=None)
async def login_page(request: Request, inertia: InertiaDep) -> InertiaResponse:
    users_state = request.app.state.users
    users_settings = users_state.settings
    oauth_error = request.query_params.get("oauth_error")
    # Only direct loopback development requests get click-to-fill credentials,
    # resolved the same way as the boot-time seeder.
    dev_accounts: list[dict[str, str]] = []
    if request.app.state.sm.settings.is_development and _is_direct_loopback(request):
        resolved = resolve_bootstrap_credentials()
        for label, email_key, password_key in _DEV_ACCOUNT_SPECS:
            if resolved[email_key] and resolved[password_key]:
                dev_accounts.append(
                    {
                        "label": label,
                        "email": resolved[email_key],
                        "password": resolved[password_key],
                    }
                )
    query_next = safe_next_or_none(request.query_params.get("next"))
    if query_next is not None:
        request.session[SESSION_NEXT_KEY] = query_next
    response = await inertia.render(
        _PAGE_LOGIN,
        {
            "csrfToken": get_csrf_token(request),
            "allow_signup": users_settings.allow_signup,
            # One entry per configured demo account, in button order. Carries
            # no passwords: each button posts to /api/users/auth/demo/{role}
            # and the server looks the account up itself. ``read_only`` is
            # here so the card can say what the visitor will and will not be
            # able to do before they click, rather than after their first
            # refused save.
            #
            # Not ``demo`` — that name belongs to the shared prop describing
            # the *current* session (``users.web.shared_props``). Page props win
            # the merge, so reusing it would have this key quietly shadow the
            # banner's on this one page.
            "demo_signin": {
                "accounts": [
                    {"role": account.role} for account in resolve_demo_accounts(users_settings)
                ],
                "read_only": users_settings.demo_read_only,
            },
            # Clear previously received credentials even on a partial reload.
            "dev_accounts": always(dev_accounts),
            # Explicit ``?next=`` wins over a stashed AuthMiddleware target.
            # Read, not popped, so reloading the login page keeps the deep link.
            "login_redirect_url": (
                query_next
                or safe_next_or_none(request.session.get(SESSION_NEXT_KEY))
                # The host owns the default for every auth provider.
                or login_redirect_url(request.app, "Users")
            ),
            "oauth_providers": users_state.oauth_providers,
            "oauth_error": oauth_error if oauth_error in OAUTH_ERROR_CODES else None,
            # Gates the "Keycloak SSO" line of the split aside: copy that
            # advertises a module should not render where it isn't installed.
            "keycloak_installed": any(
                m.meta.name == "Keycloak" for m in request.app.state.sm.modules
            ),
            # "Keep me signed in for N days" reads this rather than spelling
            # the number in the copy, so shortening the window in settings
            # cannot leave the checkbox lying about what it does.
            "remember_me_days": users_settings.remember_me_max_age_seconds // _SECONDS_PER_DAY,
        },
    )
    # HTML embeds the same secrets as JSON and must not be cached either.
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.post(
    "/logout",
    response_model=None,
    dependencies=[Depends(require_browser_origin), Depends(api_exempt(EXEMPT_LOGOUT))],
)
async def logout(
    request: Request, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)
) -> RedirectResponse:
    """POST-only to resist cross-site `<img>` logout attacks — the menu's
    logout link submits this as an Inertia form."""
    cookie_name = await end_browser_session(request, db, background_tasks)
    # 303 forces the follow-up to GET — Inertia treats the redirect as a full
    # navigation rather than replaying the POST.
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(cookie_name, path="/")
    return response


@router.get("/register", response_model=None)
async def register_page(request: Request, inertia: InertiaDep) -> InertiaResponse:
    users_settings = request.app.state.users.settings
    if not users_settings.allow_signup:
        raise HTTPException(status_code=404)
    # Drives the "verify your email" bullet and the success screen, so the
    # page never promises an email that ``on_after_register`` won't send.
    return await inertia.render(
        _PAGE_REGISTER,
        {
            "csrfToken": get_csrf_token(request),
            "require_verification": users_settings.require_verification,
        },
    )


@router.get("/forgot-password", response_model=None)
async def forgot_password_page(request: Request, inertia: InertiaDep) -> InertiaResponse:
    users_settings = request.app.state.users.settings
    return await inertia.render(
        _PAGE_FORGOT_PASSWORD,
        {
            "csrfToken": get_csrf_token(request),
            "reset_link_lifetime_minutes": (
                users_settings.reset_password_token_lifetime_seconds // _SECONDS_PER_MINUTE
            ),
            "mailer_delivers": _mailer_delivers(request),
        },
    )


@router.get("/reset-password", response_model=None)
async def reset_password_page(
    request: Request,
    inertia: InertiaDep,
    user_manager: UserManager = Depends(get_user_manager),
    token: str = "",
) -> InertiaResponse:
    """Decide the dead-link state here rather than after a failed submit.

    Typing a new password twice only to be told the link ran out an hour ago
    is the worst moment to find out. The token says so on arrival, so the page
    is handed the answer.
    """
    users_settings = request.app.state.users.settings
    preview = await preview_reset(token, user_manager)
    return await inertia.render(
        _PAGE_RESET_PASSWORD,
        {
            "csrfToken": get_csrf_token(request),
            "token": token,
            # The address the reset is for — "Save and sign in" needs it to
            # complete the sign-in without asking for it again.
            "email": preview["email"] if preview else None,
            # A missing token is its own state ("use the link from your
            # email"); this is specifically a link that was real and is not
            # any more.
            "expired": bool(token) and preview is None,
            "reset_link_lifetime_minutes": (
                users_settings.reset_password_token_lifetime_seconds // _SECONDS_PER_MINUTE
            ),
        },
    )


@router.get("/verify", response_model=None)
async def verify_page(request: Request, inertia: InertiaDep, token: str = "") -> InertiaResponse:
    users_settings = request.app.state.users.settings
    # Deliberately ignores expiry: an expired verification link is exactly
    # when the address is worth recovering, so "Resend verification" can offer
    # to send another one there instead of asking for it to be retyped.
    claims = decode_verify_token(
        token, request.app.state.users.token_secrets.verification_token_secret
    )
    return await inertia.render(
        _PAGE_VERIFY_EMAIL,
        {
            "csrfToken": get_csrf_token(request),
            "token": token,
            "email": claims.get("email") if claims else None,
            "verification_lifetime_days": (
                users_settings.verification_token_lifetime_seconds // _SECONDS_PER_DAY
            ),
        },
    )


@router.get("/invite/accept", response_model=None)
async def accept_invite_page(
    request: Request,
    inertia: InertiaDep,
    user_manager: UserManager = Depends(get_user_manager),
    token: str = "",
) -> InertiaResponse:
    """Show who the invite is for and what it grants, before asking for a password."""
    invite = await preview_invite(token, user_manager)
    return await inertia.render(
        _PAGE_ACCEPT_INVITE,
        {
            "csrfToken": get_csrf_token(request),
            "token": token,
            "invite": invite,
        },
    )


@router.get("/me", response_model=None)
async def profile_page(
    request: Request,
    inertia: InertiaDep,
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    """The signed-in user's own record, loaded rather than inferred.

    The page used to read ``auth.user.full_name`` and ``auth.user.is_verified``
    off the shared props, where neither has ever existed — ``UserContext``
    carries id, email, name and roles. The name field therefore always loaded
    blank and the badge always read "unverified". Loading the row is the fix:
    it is also the only source for ``is_external`` (which hides the password
    card) and ``last_login_at`` (which dates this browser's session).
    """
    ctx = getattr(request.state, "user", None)
    if ctx is None:
        raise HTTPException(status_code=401)
    try:
        user_id = uuid.UUID(str(ctx.id))
    except ValueError:
        # Not an account (a service key's ``svc:`` principal): refuse rather
        # than 500. The token guard already turns tokens away from pages.
        raise HTTPException(status_code=403) from None
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401)
    return await inertia.render(
        _PAGE_PROFILE,
        {"user": UserRead.model_validate(user).model_dump(mode="json")},
    )
