"""FastAPI dependencies for the api_tokens module."""

from __future__ import annotations

import uuid
from typing import Annotated

from auth.contracts.schemas import UserContext
from auth.contracts.tokens import AUTH_KIND_SESSION
from fastapi import Depends, HTTPException, Request
from simple_module_core.access.user_directory import get_user_directory
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.token_guard import GATE_SESSION, mark_token_gate
from simple_module_hosting.i18n.i18n_deps import TranslatorDep
from sqlalchemy.ext.asyncio import AsyncSession

from api_tokens.core.settings import ApiTokensSettings
from api_tokens.credentials.device_service import DeviceAuthService
from api_tokens.credentials.service import ApiTokenService, TokenError


async def get_api_token_service(
    request: Request, db: AsyncSession = Depends(get_db)
) -> ApiTokenService:
    return ApiTokenService(db, get_user_directory(request.app))


async def get_device_auth_service(db: AsyncSession = Depends(get_db)) -> DeviceAuthService:
    return DeviceAuthService(db)


def get_secret_key(request: Request) -> str:
    return request.app.state.sm.settings.secret_key


def get_settings(request: Request) -> ApiTokensSettings:
    return request.app.state.api_tokens.settings


async def require_session_principal(request: Request, t: TranslatorDep) -> UserContext:
    """The signed-in person — refusing any token-authenticated request.

    Tokens may not mint, list or revoke tokens: a leaked token must not be
    able to make itself permanent by creating a sibling, or hide by revoking
    the one an administrator would look for. That covers a provider's own
    bearer credential too (``auth_kind == "bearer"``): a fifteen-minute access
    token must not become a year-long PAT. Only a cookie session qualifies, so
    any request carrying an ``Authorization`` header is refused outright.
    """
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail=t.t("auth.errors.not_authenticated"))
    if (
        getattr(user, "auth_kind", None) != AUTH_KIND_SESSION
        or getattr(user, "scopes", None) is not None
        or "authorization" in request.headers
    ):
        raise HTTPException(status_code=403, detail=t.t("api_tokens.errors.session_required"))
    return user


mark_token_gate(require_session_principal, GATE_SESSION)


def user_uuid(user: UserContext, t) -> uuid.UUID:
    """The signed-in user's id as a UUID; 403 for a principal that is not an account."""
    try:
        return uuid.UUID(str(user.id))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=403, detail=t.t("api_tokens.errors.session_required")
        ) from None


def http_error(t, exc: TokenError) -> HTTPException:
    """Translate a service refusal into a 422 the pages can show as-is."""
    return HTTPException(status_code=422, detail=t.t(exc.key, **exc.params))


ApiTokenServiceDep = Annotated[ApiTokenService, Depends(get_api_token_service)]
DeviceAuthServiceDep = Annotated[DeviceAuthService, Depends(get_device_auth_service)]
SettingsDep = Annotated[ApiTokensSettings, Depends(get_settings)]
SessionPrincipal = Annotated[UserContext, Depends(require_session_principal)]
