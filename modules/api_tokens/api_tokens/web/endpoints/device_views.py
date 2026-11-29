"""Browser approval views for RFC 8628 CLI device login.

Strictly session-only (``require_session_principal``) and CSRF-protected on
mutations: an API token can never approve a device login request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from simple_module_core.access.tenancy import TenancyMode, UserTenant, user_tenants
from simple_module_db import TenantIsolationError
from simple_module_hosting.auth.api_equivalent import EXEMPT_TOKEN_MANAGEMENT, api_exempt
from simple_module_hosting.auth.csrf import RequiresCsrf
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_hosting.i18n.i18n_deps import TranslatorDep
from simple_module_hosting.rate_limit.rate_limit_deps import RateLimit
from simple_module_inertia import InertiaResponse

from api_tokens.contracts.schemas import DeviceApproveRequest, DeviceDenyRequest
from api_tokens.core.constants import (
    DEVICE_DEFAULT_EXPIRY_DAYS,
    EXPIRY_PRESETS_DAYS,
    PAGE_DEVICE_APPROVE,
    Permissions,
)
from api_tokens.credentials.device_crypto import format_user_code, normalize_user_code
from api_tokens.credentials.device_service import DeviceAuthError
from api_tokens.credentials.scopes import assignable_scopes, check_subset
from api_tokens.credentials.service import TokenError
from api_tokens.models import DeviceAuthRequest
from api_tokens.web.deps import (
    ApiTokenServiceDep,
    DeviceAuthServiceDep,
    SessionPrincipal,
    SettingsDep,
    get_secret_key,
    http_error,
    require_session_principal,
    user_uuid,
)

router = APIRouter(
    prefix="/device",
    dependencies=[
        Depends(require_session_principal),
        Depends(RequiresPermission(Permissions.USE)),
    ],
)

_MUTATION_DEPS = [
    Depends(RequiresCsrf()),
    Depends(api_exempt(EXEMPT_TOKEN_MANAGEMENT)),
    Depends(RateLimit("20/minute", key="user")),
]


def _is_multi_tenant(request: Request) -> bool:
    sm = getattr(request.app.state, "sm", None)
    return getattr(sm, "tenancy", TenancyMode.SINGLE) is TenancyMode.MULTI


def _preselect_tenant(
    memberships: list[UserTenant], hint: str | None, active_tenant_id: str | None
) -> str | None:
    if not memberships:
        return None
    if hint:
        for m in memberships:
            if m.slug == hint or m.id == hint:
                return m.id
    if active_tenant_id:
        for m in memberships:
            if m.id == active_tenant_id:
                return m.id
    return memberships[0].id


def _request_info(req: DeviceAuthRequest, display_code: str) -> dict[str, object]:
    return {
        "id": str(req.id),
        "user_code": display_code,
        "client_name": req.client_name,
        "hostname": req.hostname,
        "tenant_hint": req.tenant_hint,
        "expires_at": req.expires_at.isoformat(),
    }


async def _base_props(
    request: Request,
    settings: SettingsDep,
    owner_id: str,
    *,
    code: str = "",
    req: DeviceAuthRequest | None = None,
    lookup_error: str | None = None,
    outcome: str | None = None,
    token_name: str | None = None,
) -> dict[str, object]:
    memberships = await user_tenants(request.app, owner_id)
    multi = _is_multi_tenant(request)
    tenant_list = memberships if memberships is not None else []
    hint = req.tenant_hint if req is not None else None
    active_id = getattr(request.state, "tenant_id", None)
    presets = [d for d in EXPIRY_PRESETS_DAYS if d <= settings.max_lifetime_days] or [
        settings.max_lifetime_days
    ]
    default_days = min(DEVICE_DEFAULT_EXPIRY_DAYS, settings.max_lifetime_days)
    if default_days not in presets:
        default_days = presets[-1]
    return {
        "code": code,
        "request_info": _request_info(req, code) if req is not None else None,
        "lookup_error": lookup_error,
        "server_origin": str(request.base_url).rstrip("/"),
        "tenants": [
            {"id": m.id, "slug": m.slug, "name": m.name, "role": m.role} for m in tenant_list
        ],
        "selected_tenant_id": _preselect_tenant(tenant_list, hint, active_id),
        "multi_tenant": multi,
        "scopes": await assignable_scopes(request),
        "default_expiry_days": default_days,
        "max_lifetime_days": settings.max_lifetime_days,
        "expiry_presets": presets,
        "outcome": outcome,
        "token_name": token_name,
    }


@router.get(
    "",
    response_model=None,
    dependencies=[Depends(RateLimit("30/minute", key="user"))],
)
async def device_page(
    request: Request,
    inertia: InertiaDep,
    user: SessionPrincipal,
    service: DeviceAuthServiceDep,
    settings: SettingsDep,
    t: TranslatorDep,
    code: str | None = Query(default=None, max_length=32),
) -> InertiaResponse:
    owner = user_uuid(user, t)
    req: DeviceAuthRequest | None = None
    lookup_error: str | None = None
    display_code = ""
    if code and code.strip():
        normalized = normalize_user_code(code)
        display_code = format_user_code(normalized) if normalized else code.strip()
        req, err_key = await service.lookup_by_user_code(code)
        if err_key is not None:
            lookup_error = t.t(err_key)
    props = await _base_props(
        request,
        settings,
        str(owner),
        code=display_code,
        req=req,
        lookup_error=lookup_error,
    )
    return await inertia.render(PAGE_DEVICE_APPROVE, props)


@router.post("/approve", response_model=None, dependencies=_MUTATION_DEPS)
async def device_approve(
    body: DeviceApproveRequest,
    request: Request,
    inertia: InertiaDep,
    user: SessionPrincipal,
    device_service: DeviceAuthServiceDep,
    token_service: ApiTokenServiceDep,
    settings: SettingsDep,
    t: TranslatorDep,
) -> InertiaResponse:
    owner = user_uuid(user, t)
    if not await token_service.has_usable_account(owner):
        raise HTTPException(status_code=400, detail=t.t("api_tokens.errors.account_required"))
    try:
        req = await device_service.resolve_for_submission(
            user_code=body.user_code, request_id=body.request_id
        )
    except DeviceAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=t.t(exc.key)) from None

    chosen_tenant_id: str | None = body.tenant_id
    memberships = await user_tenants(request.app, str(owner))
    if _is_multi_tenant(request):
        valid_ids = {m.id for m in (memberships or ())}
        if not chosen_tenant_id or chosen_tenant_id not in valid_ids:
            raise HTTPException(
                status_code=403, detail=t.t("api_tokens.device.errors.tenant_invalid")
            )
    elif memberships is not None and chosen_tenant_id is not None:
        if chosen_tenant_id not in {m.id for m in memberships}:
            raise HTTPException(
                status_code=403, detail=t.t("api_tokens.device.errors.tenant_invalid")
            )

    try:
        scopes = check_subset(
            body.scopes, await assignable_scopes(request), "api_tokens.errors.scope_not_held"
        )
        _, token = await device_service.approve(
            req=req,
            owner_user_id=owner,
            tenant_id=chosen_tenant_id,
            scopes=scopes,
            expires_in_days=body.expires_in_days,
            max_lifetime_days=settings.max_lifetime_days,
            secret_key=get_secret_key(request),
            token_service=token_service,
        )
    except DeviceAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=t.t(exc.key)) from None
    except TokenError as exc:
        raise http_error(t, exc) from None
    except TenantIsolationError:
        raise HTTPException(
            status_code=409, detail=t.t("api_tokens.errors.tenant_required")
        ) from None

    normalized = normalize_user_code(body.user_code)
    display_code = format_user_code(normalized) if normalized else body.user_code.strip()
    props = await _base_props(
        request,
        settings,
        str(owner),
        code=display_code,
        outcome="approved",
        token_name=token.name,
    )
    return await inertia.render(PAGE_DEVICE_APPROVE, props)


@router.post("/deny", response_model=None, dependencies=_MUTATION_DEPS)
async def device_deny(
    body: DeviceDenyRequest,
    request: Request,
    inertia: InertiaDep,
    user: SessionPrincipal,
    device_service: DeviceAuthServiceDep,
    settings: SettingsDep,
    t: TranslatorDep,
) -> InertiaResponse:
    owner = user_uuid(user, t)
    try:
        req = await device_service.resolve_for_submission(
            user_code=body.user_code, request_id=body.request_id
        )
        await device_service.deny(req=req, user_id=owner)
    except DeviceAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=t.t(exc.key)) from None
    normalized = normalize_user_code(body.user_code)
    display_code = format_user_code(normalized) if normalized else body.user_code.strip()
    props = await _base_props(
        request,
        settings,
        str(owner),
        code=display_code,
        outcome="denied",
    )
    return await inertia.render(PAGE_DEVICE_APPROVE, props)
