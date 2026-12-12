"""Inertia view routes for admin user management."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from simple_module_db.engine.deps import get_db
from simple_module_db.queries.pagination import PageParams, clamp_page
from simple_module_hosting.auth.api_equivalent import api_equivalent
from simple_module_hosting.auth.csrf import RequiresCsrf
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_hosting.frontend.pagination import lenient_page_params
from simple_module_hosting.i18n.i18n_deps import TranslatorDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse

from users.admin.linked_sign_ins import linked_sign_ins_for
from users.admin.presenters import roles_payload
from users.admin.recent_activity import recent_activity_for
from users.admin.service import UserService
from users.core.constants import Permissions, sanitize_list_filters
from users.core.exceptions import UserNotFoundError
from users.mailer import mailer_delivers, request_mail_options
from users.web.deps import get_user_service

router = APIRouter()

_PAGE_ADMIN_INDEX = "Users/Users/Index"
_PAGE_ADMIN_ADD = "Users/Users/AddPeople"
_PAGE_ADMIN_EDIT = "Users/Users/Edit"

_SECONDS_PER_DAY = 60 * 60 * 24
_MAILER_SMTP = "smtp"
_MAILER_CONSOLE = "console"


@router.get(
    "/",
    response_model=None,
    dependencies=[Depends(RequiresPermission(Permissions.MANAGE))],
)
async def admin_index(
    request: Request,
    inertia: InertiaDep,
    service: UserService = Depends(get_user_service),
    params: PageParams = Depends(lenient_page_params(20)),
    q: str | None = None,
    status: str | None = None,
    role: str | None = None,
    verified: str | None = None,
    sort: str = "email",
    order: str = "asc",
) -> InertiaResponse:
    clean_status, clean_verified, clean_sort, clean_order = sanitize_list_filters(
        status, verified, sort, order
    )
    # ``lenient_page_params`` normalises (and tolerates garbage like ``?page=abc``),
    # so the pagination prop echoes the values the query actually ran with
    # instead of rendering page-1 rows labelled "Page 0".
    page, per_page = params.page, params.per_page
    filters = {
        "per_page": per_page,
        "search": q,
        "status": clean_status,
        "role_name": role or None,
        "verified": clean_verified,
        "sort": clean_sort,
        "order": clean_order,
    }
    # Fill cold summary caches before the list query opens a request transaction.
    roles = await service.list_roles()
    aggregates = await service.count_user_states()
    users, total = await service.list_users(page=page, include_total=True, **filters)
    # A page requested past the end (a stale ?page= link, or the last row on
    # that page just got deleted) must be clamped and re-queried — otherwise
    # the client gets an empty `users` list with a nonzero `total`, which
    # renders a blank table instead of the last real page.
    assert total is not None
    clamped = clamp_page(page, total, per_page)
    if clamped != page:
        page = clamped
        users, total = await service.list_users(page=page, include_total=True, **filters)
    return await inertia.render(
        _PAGE_ADMIN_INDEX,
        {
            "users": [u.model_dump(mode="json") for u in users],
            "pagination": {"page": page, "per_page": per_page, "total": total},
            "aggregates": aggregates,
            "query": q or "",
            "roles": [r.model_dump(mode="json") for r in roles],
            "filters": {
                "status": clean_status or "all",
                "role": role or "",
                "verified": clean_verified or "all",
                "sort": clean_sort,
                "order": clean_order,
            },
        },
    )


@router.get(
    "/add",
    response_model=None,
    dependencies=[Depends(RequiresPermission(Permissions.MANAGE))],
)
async def admin_add_people_page(
    request: Request,
    inertia: InertiaDep,
) -> InertiaResponse:
    """One screen for both ways of adding people, chosen by a mode switch.

    Create and invite were separate pages reached from separate buttons, which
    made an admin decide between them before seeing what either involved. They
    take almost the same inputs and differ in one respect — who sets the
    password — so the choice belongs inside the form.
    """
    users_state = getattr(request.app.state, "users", None)
    mailer = getattr(users_state, "mailer", None)
    settings = getattr(users_state, "settings", None)
    delivers = mailer_delivers(mailer, **request_mail_options(mailer, request))
    return await inertia.render(
        _PAGE_ADMIN_ADD,
        {
            "roles": await roles_payload(request.app),
            # Drives the copy-link panel: when nothing can be delivered, the
            # invite mode has to hand the link back instead.
            "mailer_delivers": delivers,
            # Named, not just "off": "Mailer is console" tells an admin which
            # setting to go and change, which "mail is disabled" does not.
            "mailer_name": _MAILER_SMTP if delivers else _MAILER_CONSOLE,
            # The footer note states the expiry rather than hardcoding "7
            # days", so shortening the lifetime cannot leave the page lying.
            "invite_expiry_days": (
                getattr(settings, "verification_token_lifetime_seconds", _SECONDS_PER_DAY)
                // _SECONDS_PER_DAY
            ),
        },
    )


@router.get(
    "/invite",
    response_model=None,
    dependencies=[Depends(RequiresPermission(Permissions.MANAGE))],
)
async def admin_invite_redirect() -> RedirectResponse:
    """Old invite URL — the flow merged into /admin/users/add."""
    return RedirectResponse("/admin/users/add?mode=invite", status_code=307)


@router.get(
    "/create",
    response_model=None,
    dependencies=[Depends(RequiresPermission(Permissions.MANAGE))],
)
async def admin_create_redirect() -> RedirectResponse:
    """Old create URL — the flow merged into /admin/users/add."""
    return RedirectResponse("/admin/users/add?mode=create", status_code=307)


@router.get(
    "/{user_id}",
    response_model=None,
    dependencies=[Depends(RequiresPermission(Permissions.MANAGE))],
)
async def admin_edit_page(
    user_id: str,
    request: Request,
    inertia: InertiaDep,
    t: TranslatorDep,
    service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    try:
        uid = uuid.UUID(user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404) from exc
    try:
        user_item = await service.get_list_item(uid)
    except UserNotFoundError:
        raise HTTPException(status_code=404) from None
    has_permissions = any(m.meta.name == "Permissions" for m in request.app.state.sm.modules)
    linked_sign_ins, has_duplicates = await linked_sign_ins_for(request, uid, db)
    return await inertia.render(
        _PAGE_ADMIN_EDIT,
        {
            "user": user_item.model_dump(mode="json"),
            "roles": await roles_payload(request.app),
            "has_permissions_module": has_permissions,
            # ``None`` when the audit_log module is not installed — the card
            # is then absent rather than empty, which is the honest rendering
            # of "this deployment does not record activity".
            "recent_activity": await recent_activity_for(request, uid, db, t),
            "linked_sign_ins": linked_sign_ins,
            "has_duplicate_linked_sign_ins": has_duplicates,
        },
    )


@router.delete(
    "/{user_id}/linked-sign-ins/{oauth_account_id}",
    dependencies=[
        Depends(RequiresPermission(Permissions.MANAGE)),
        Depends(RequiresCsrf()),
        Depends(api_equivalent("DELETE", "/api/users/admin/{user_id}/linked-sign-ins/{link_id}")),
    ],
)
async def admin_unlink_sign_in(
    user_id: uuid.UUID,
    oauth_account_id: uuid.UUID,
    service: UserService = Depends(get_user_service),
) -> RedirectResponse:
    try:
        await service.unlink_sign_in(user_id, oauth_account_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404) from None
    return RedirectResponse(f"/admin/users/{user_id}", status_code=303)
