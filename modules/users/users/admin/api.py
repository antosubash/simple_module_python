"""Admin REST endpoints for the users module."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi import status as http_status
from fastapi_users import exceptions as fa_exceptions
from simple_module_core.eventing.events import EventBus
from simple_module_db import RequestSession
from simple_module_db.engine.deps import get_db
from simple_module_db.queries.pagination import PageParams
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.pagination import page_params
from sqlalchemy.ext.asyncio import AsyncSession

from users.accounts.session_ctx import invalidate_session_user_ctx
from users.admin.api_detail import detail_router
from users.admin.events import publish_admin_event
from users.admin.links import admin_link_base
from users.admin.service import UserService
from users.contracts.events import (
    RoleAssigned,
    UserCreated,
    UserDeleted,
    UserDisabled,
    UserInvited,
)
from users.contracts.schemas import (
    PasswordResetLink,
    RoleAssignment,
    UserAdminCreate,
    UserDetailsUpdate,
    UserInvite,
    UserListItem,
)
from users.core.constants import Permissions, sanitize_list_filters
from users.core.exceptions import (
    EmailAlreadyExistsError,
    ExternalUserNoPasswordError,
    UserNotFoundError,
)
from users.invites.bulk import bulk_router
from users.invites.resend import resend_router
from users.mailer import request_mail_options
from users.web.deps import get_event_bus, get_mailer, get_user_service

_DUPLICATE_EMAIL = "A user with this email already exists."

admin_router = APIRouter(
    prefix="/admin",
    dependencies=[Depends(RequiresPermission(Permissions.MANAGE))],
    tags=["users-admin"],
)

# Bulk invite and resend live in their own modules (this file is near the
# 300-line cap) but mount here so they inherit the users.manage guard above.
admin_router.include_router(detail_router)
admin_router.include_router(bulk_router)
admin_router.include_router(resend_router)


@admin_router.get("", response_model=list[UserListItem])
async def admin_list_users(
    params: PageParams = Depends(page_params(20)),
    q: str | None = None,
    status: str | None = None,
    role: str | None = None,
    verified: str | None = None,
    sort: str = "email",
    order: str = "asc",
    service: UserService = Depends(get_user_service),
):
    """List all users (paginated, optional search and filters)."""
    _status, _verified, _sort, _order = sanitize_list_filters(status, verified, sort, order)
    items, _ = await service.list_users(
        include_total=False,
        page=params.page,
        per_page=params.per_page,
        search=q,
        status=_status,
        role_name=role or None,
        verified=_verified,
        sort=_sort,
        order=_order,
    )
    return items


@admin_router.post(
    "/invite",
    response_model=UserListItem,
    status_code=http_status.HTTP_201_CREATED,
)
async def admin_invite_user(
    data: UserInvite,
    request: Request,
    bus: EventBus = Depends(get_event_bus),
    service: UserService = Depends(get_user_service),
    mailer=Depends(get_mailer),
    db: RequestSession = Depends(get_db),
):
    """Invite a new user by email, optionally assigning roles."""
    invited_by = getattr(request.state, "user", None)
    invited_by_name = invited_by.name if invited_by else "Administrator"
    try:
        user, token = await service.invite(
            data.email, data.full_name, data.role_names, invited_by=invited_by
        )
    except fa_exceptions.UserAlreadyExists:
        raise HTTPException(status_code=409, detail=_DUPLICATE_EMAIL) from None
    invited_email = user.email or data.email
    mail_options = request_mail_options(mailer, request)
    db.on_commit(lambda: mailer.send_invite(invited_email, token, invited_by_name, **mail_options))
    await publish_admin_event(
        bus,
        UserInvited(
            user_id=user.id,
            email=invited_email,
            invited_by=(str(invited_by.id) if invited_by else None),
        ),
        db,
    )
    return service.to_list_item(user)


@admin_router.post(
    "",
    response_model=UserListItem,
    status_code=http_status.HTTP_201_CREATED,
)
async def admin_create_user(
    data: UserAdminCreate,
    request: Request,
    bus: EventBus = Depends(get_event_bus),
    service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
):
    """Create an active+verified user with an admin-set password."""
    creator = getattr(request.state, "user", None)
    created_by = str(creator.id) if creator else None
    try:
        user = await service.create_user(
            data.email,
            data.password,
            data.full_name,
            data.role_names,
            created_by=created_by,
        )
    except fa_exceptions.UserAlreadyExists:
        raise HTTPException(status_code=409, detail=_DUPLICATE_EMAIL) from None
    except fa_exceptions.InvalidPasswordException as exc:
        raise HTTPException(400, exc.reason, headers={"X-Error-Field": "password"}) from None
    await publish_admin_event(
        bus, UserCreated(user_id=user.id, email=user.email or data.email, created_by=created_by), db
    )
    return service.to_list_item(user)


@admin_router.patch("/{user_id}", response_model=UserListItem)
async def admin_update_user(
    user_id: uuid.UUID,
    data: UserDetailsUpdate,
    request: Request,
    service: UserService = Depends(get_user_service),
):
    """Update a user's email and full name."""
    try:
        has_name = "full_name" in data.model_fields_set
        user = await service.update_details(
            user_id, data.email, data.full_name, update_full_name=has_name
        )
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    except EmailAlreadyExistsError:
        raise HTTPException(status_code=409, detail=_DUPLICATE_EMAIL) from None
    invalidate_session_user_ctx(request, user.id)
    return service.to_list_item(user)


@admin_router.delete("/{user_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def admin_delete_user(
    user_id: uuid.UUID,
    request: Request,
    bus: EventBus = Depends(get_event_bus),
    service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
):
    """Hard-delete a user. An admin cannot delete their own account."""
    actor = getattr(request.state, "user", None)
    if actor is not None and str(user_id) == actor.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")
    try:
        await service.delete_user(user_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    await publish_admin_event(bus, UserDeleted(user_id=user_id), db)
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


@admin_router.patch("/{user_id}/disable", response_model=UserListItem)
async def admin_disable_user(
    user_id: uuid.UUID,
    bus: EventBus = Depends(get_event_bus),
    service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
):
    """Disable a user account (sets is_active=False and disabled_at)."""
    try:
        user = await service.disable(user_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    await publish_admin_event(bus, UserDisabled(user_id=user.id), db)
    return service.to_list_item(user)


@admin_router.patch("/{user_id}/enable", response_model=UserListItem)
async def admin_enable_user(
    user_id: uuid.UUID,
    service: UserService = Depends(get_user_service),
):
    """Re-enable a previously disabled user account."""
    try:
        user = await service.enable(user_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    return service.to_list_item(user)


@admin_router.patch("/{user_id}/unlock", response_model=UserListItem)
async def admin_unlock_user(
    user_id: uuid.UUID,
    service: UserService = Depends(get_user_service),
):
    """Lift a login lockout (GH #530) before its cooldown ends."""
    try:
        user = await service.unlock(user_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    return service.to_list_item(user)


@admin_router.put("/{user_id}/roles", response_model=UserListItem)
async def admin_set_roles(
    user_id: uuid.UUID,
    data: RoleAssignment,
    request: Request,
    bus: EventBus = Depends(get_event_bus),
    service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
):
    """Replace a user's role assignments."""
    assigned_by = getattr(request.state, "user", None)
    try:
        previous = await service.get_with_roles(user_id)
        previous_roles = {r.name for r in previous.roles} if previous else set()
        user = await service.set_roles(
            user_id,
            data.role_names,
            assigned_by=str(assigned_by.id) if assigned_by else None,
        )
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    for role in user.roles:
        if role.name not in previous_roles:
            await publish_admin_event(bus, RoleAssigned(user_id=user.id, role_name=role.name), db)
    return service.to_list_item(user)


@admin_router.patch("/{user_id}/verify", response_model=UserListItem)
async def admin_mark_verified(
    user_id: uuid.UUID,
    service: UserService = Depends(get_user_service),
):
    """Mark a user verified. Idempotent."""
    try:
        user = await service.mark_verified(user_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    return service.to_list_item(user)


@admin_router.post("/{user_id}/reset-password-link", response_model=PasswordResetLink)
async def admin_reset_password_link(
    user_id: uuid.UUID,
    request: Request,
    service: UserService = Depends(get_user_service),
):
    """Generate a password-reset link for the given user (admin copy)."""
    try:
        link = await service.generate_reset_link(user_id, admin_link_base(request))
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    except ExternalUserNoPasswordError:
        raise HTTPException(
            status_code=409,
            detail="External (SSO) users have no password to reset",
        ) from None
    return PasswordResetLink(link=link)
