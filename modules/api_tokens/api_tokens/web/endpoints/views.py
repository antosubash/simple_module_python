"""Inertia pages: ``/api-tokens/`` (your own tokens), ``/admin/api-tokens/`` (all).

Both pages only render; changes use the JSON API so a new token's secret
reaches the page as data, not as a redirect. The shared client handles CSRF.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from simple_module_db import TenantIsolationError
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_hosting.i18n.i18n_deps import TranslatorDep
from simple_module_inertia import InertiaResponse

from api_tokens.core.constants import (
    EXPIRY_PRESETS_DAYS,
    Permissions,
)
from api_tokens.credentials.scopes import assignable_roles, assignable_scopes, scope_groups
from api_tokens.web.deps import (
    ApiTokenServiceDep,
    SessionPrincipal,
    SettingsDep,
    require_session_principal,
    user_uuid,
)
from api_tokens.web.endpoints.admin_api import tenant_token_views

router = APIRouter(
    dependencies=[Depends(require_session_principal), Depends(RequiresPermission(Permissions.USE))]
)
admin_router = APIRouter(
    dependencies=[
        Depends(require_session_principal),
        Depends(RequiresPermission(Permissions.MANAGE)),
    ]
)


def _form_props(max_days: int) -> dict:
    return {
        "max_lifetime_days": max_days,
        "expiry_presets": [d for d in EXPIRY_PRESETS_DAYS if d <= max_days] or [max_days],
    }


@router.get("/", response_model=None)
async def index(
    request: Request,
    inertia: InertiaDep,
    user: SessionPrincipal,
    service: ApiTokenServiceDep,
    settings: SettingsDep,
    t: TranslatorDep,
    limit: int = Query(100, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> InertiaResponse:
    tokens = await service.list_for_owner(user_uuid(user, t), limit=limit + 1, offset=offset)
    scopes = await assignable_scopes(request)
    return await inertia.render(
        "ApiTokens/Index",
        {
            "tokens": [service.to_view(tok).model_dump(mode="json") for tok in tokens[:limit]],
            "pagination": {"limit": limit, "offset": offset, "has_more": len(tokens) > limit},
            "scopes": scopes,
            "scope_groups": scope_groups(request, scopes, t.t),
            **_form_props(settings.max_lifetime_days),
        },
    )


@admin_router.get("/", response_model=None)
async def admin_index(
    request: Request,
    inertia: InertiaDep,
    service: ApiTokenServiceDep,
    settings: SettingsDep,
    t: TranslatorDep,
    limit: int = Query(100, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> InertiaResponse:
    scopes = await assignable_scopes(request)
    try:
        views = await tenant_token_views(service, limit=limit + 1, offset=offset)
        tenant_required = False
    except TenantIsolationError:
        # Strict tenancy with no active tenant: nothing to list, and nowhere
        # to create a service key. The page says so instead of a 500.
        views, tenant_required = [], True
    return await inertia.render(
        "ApiTokens/Admin",
        {
            "tokens": [v.model_dump(mode="json") for v in views[:limit]],
            "pagination": {"limit": limit, "offset": offset, "has_more": len(views) > limit},
            "scopes": scopes,
            "scope_groups": scope_groups(request, scopes, t.t),
            "roles": assignable_roles(request),
            "tenant_required": tenant_required,
            **_form_props(settings.max_lifetime_days),
        },
    )
