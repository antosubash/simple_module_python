"""JSON API for tenants, memberships and invitations (mounted at /api/tenants).

Tenant-level operations act on the request's *active* tenant (``/current``),
never on a tenant id from the URL: tenant roles grant permissions only inside
the active tenant, and taking the id from the path would let them reach any
other. Cross-tenant operations live in ``admin_api`` behind platform
permissions.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from simple_module_core.access.permissions import grants
from simple_module_core.access.user_directory import get_user_directory
from simple_module_hosting.auth.permissions import RequiresPermission, resolved_permissions_for
from simple_module_hosting.auth.token_guard import (
    GATE_SESSION,
    Authenticated,
    TokenAllowed,
    is_token_principal,
    mark_token_gate,
)
from simple_module_hosting.frontend.pagination import PageParamsDep
from simple_module_hosting.pipeline.public_urls import public_origin

from tenants.contracts.schemas import (
    InvitationCreate,
    InvitationIssued,
    InvitationView,
    MemberPage,
    MemberView,
    MyTenantView,
    RoleChange,
    TenantCreate,
)
from tenants.core.constants import MembershipRole, Permissions, TenantStatus
from tenants.core.errors import TenantError
from tenants.invitations.mail import invitation_emailed
from tenants.models import Membership
from tenants.resolution.resolver import switch_active
from tenants.web.deps import (
    ActiveTenantDep,
    InvitationServiceDep,
    ManagerDep,
    TenantServiceDep,
    UserIdDep,
)

router = APIRouter()


async def require_session_only() -> None:
    """Session-only gate: a token is pinned to one tenant, so switching, leaving
    or accepting an invitation has no meaning for it. The token guard refuses
    tokens before this runs; the body is a no-op."""


mark_token_gate(require_session_only, GATE_SESSION)
_SESSION_ONLY = [Depends(Authenticated()), Depends(require_session_only)]

_VIEW = [Depends(RequiresPermission(Permissions.MEMBERS_VIEW))]
_MANAGE = [Depends(RequiresPermission(Permissions.MEMBERS_MANAGE))]


def _email_of(request: Request) -> str | None:
    return getattr(getattr(request.state, "user", None), "email", None)


async def _email_verified(request: Request, invitations: Any, user_id: str) -> bool:
    """Read email proof fresh from the directory; the session's principal is a
    sign-in-time snapshot. Providers that don't track it (Keycloak) fall back to
    the principal's token claim (#623)."""
    found = await get_user_directory(request.app).get_many(invitations.db, [user_id])
    known = found[user_id].email_verified if user_id in found else None
    if known is not None:
        return known
    return getattr(getattr(request.state, "user", None), "email_verified", False) is True


@router.get(
    "/",
    response_model=list[MyTenantView],
    dependencies=[Depends(Authenticated()), Depends(TokenAllowed())],
)
async def list_mine(
    request: Request, user_id: UserIdDep, service: TenantServiceDep
) -> list[MyTenantView]:
    rows = await service.list_for_user(user_id)
    user = getattr(request.state, "user", None)
    if is_token_principal(user):
        # A token is pinned to one tenant: show only that one (and only while
        # the owner still has a membership row there), never the owner's others.
        pinned = getattr(user, "tenant_id", None)
        rows = [(t, role) for t, role in rows if pinned is not None and t.id == pinned]
    return [MyTenantView(**t.model_dump(), role=role) for t, role in rows]


@router.post(
    "/",
    response_model=MyTenantView,
    status_code=201,
    dependencies=[Depends(Authenticated()), Depends(TokenAllowed())],
)
async def create_tenant(
    data: TenantCreate, request: Request, user_id: UserIdDep, service: TenantServiceDep
) -> MyTenantView:
    settings = request.app.state.tenants.settings
    is_platform = grants(resolved_permissions_for(request), Permissions.PLATFORM_MANAGE)
    # Self-service is a browser-session shortcut; a token must hold the
    # (scope-capped) platform permission whatever the setting says.
    token = is_token_principal(getattr(request.state, "user", None))
    if not is_platform and token:
        raise TenantError("token_cannot_create_tenant", status_code=403)
    if not is_platform and not settings.allow_self_service:
        raise TenantError("self_service_disabled", status_code=403)
    tenant = await service.create_tenant(
        data, owner_user_id=user_id, owner_email=_email_of(request)
    )
    # A token principal has no session to switch; it stays pinned to its tenant.
    if not is_token_principal(getattr(request.state, "user", None)):
        switch_active(request, tenant.id)
    return MyTenantView(**tenant.model_dump(), role=MembershipRole.OWNER)


@router.post("/{tenant_id}/switch", status_code=204, dependencies=_SESSION_ONLY)
async def switch_tenant(
    tenant_id: str, request: Request, user_id: UserIdDep, service: TenantServiceDep
) -> Response:
    membership = await service.get_membership(tenant_id, user_id)
    tenant = await service.get(tenant_id) if membership else None
    # Same answer for "no such tenant" and "not yours": ids are not enumerable.
    if membership is None or tenant is None:
        raise TenantError("not_found", status_code=404)
    if tenant.status != TenantStatus.ACTIVE:
        raise TenantError("tenant_suspended", status_code=409)
    switch_active(request, tenant_id)
    return Response(status_code=204)


# ── active tenant: members ─────────────────────────────────────


def _member_view(m: Membership) -> MemberView:
    return MemberView(user_id=m.user_id, email=m.email, role=m.role, joined_at=m.created_at)


@router.get("/current/members", response_model=MemberPage, dependencies=_VIEW)
async def list_members(
    ctx: ActiveTenantDep, service: TenantServiceDep, params: PageParamsDep
) -> MemberPage:
    page = await service.list_members(ctx.tenant_id, params)
    return MemberPage(
        **page.model_dump(exclude={"items"}), items=[_member_view(m) for m in page.items]
    )


@router.patch("/current/members/{user_id}", response_model=MemberView, dependencies=_MANAGE)
async def change_role(
    user_id: str, data: RoleChange, ctx: ManagerDep, service: TenantServiceDep
) -> MemberView:
    m = await service.change_role(ctx.tenant_id, user_id, data.role, actor_role=ctx.role)
    return _member_view(m)


@router.delete("/current/members/{user_id}", status_code=204, dependencies=_MANAGE)
async def remove_member(user_id: str, ctx: ManagerDep, service: TenantServiceDep) -> Response:
    await service.remove_member(ctx.tenant_id, user_id, actor_role=ctx.role)
    return Response(status_code=204)


@router.delete("/current/membership", status_code=204, dependencies=_SESSION_ONLY)
async def leave(ctx: ActiveTenantDep, service: TenantServiceDep) -> Response:
    """Leave the active tenant. The last owner cannot leave."""
    await service.remove_member(ctx.tenant_id, ctx.user_id, actor_role=ctx.role)
    return Response(status_code=204)


# ── active tenant: invitations ─────────────────────────────────


@router.get("/current/invitations", response_model=list[InvitationView], dependencies=_MANAGE)
async def list_invitations(
    ctx: ManagerDep, invitations: InvitationServiceDep
) -> list[InvitationView]:
    return [InvitationView(**i.model_dump()) for i in await invitations.list_pending(ctx.tenant_id)]


@router.post(
    "/current/invitations",
    response_model=InvitationIssued,
    status_code=201,
    dependencies=_MANAGE,
)
async def invite(
    data: InvitationCreate,
    request: Request,
    ctx: ManagerDep,
    invitations: InvitationServiceDep,
) -> InvitationIssued:
    invitation, token, url = await invitations.create(
        # Never request.base_url: it comes from the Host header, and this link
        # also travels in InvitationCreated for a mailer to send.
        ctx.tenant_id,
        data,
        base_url=public_origin(
            request.app.state.host.settings, request.app.state.tenants.settings.public_base_url
        ),
    )
    return InvitationIssued(
        **invitation.model_dump(), token=token, accept_url=url, emailed=invitation_emailed(url)
    )


@router.delete("/current/invitations/{invitation_id}", status_code=204, dependencies=_MANAGE)
async def revoke_invitation(
    invitation_id: int, ctx: ManagerDep, invitations: InvitationServiceDep
) -> Response:
    await invitations.revoke(ctx.tenant_id, invitation_id)
    return Response(status_code=204)


@router.post("/invitations/accept", response_model=MyTenantView, dependencies=_SESSION_ONLY)
async def accept_invitation(
    payload: dict[str, str],
    request: Request,
    user_id: UserIdDep,
    invitations: InvitationServiceDep,
) -> MyTenantView:
    email = _email_of(request)
    if not email:
        raise TenantError("invitation_email_mismatch", status_code=403)
    tenant = await invitations.accept(
        payload.get("token", ""),
        user_id=user_id,
        user_email=email,
        email_verified=await _email_verified(request, invitations, user_id),
    )
    switch_active(request, tenant.id)
    membership = await invitations.tenants.get_membership(tenant.id, user_id)
    role = membership.role if membership else MembershipRole.MEMBER
    return MyTenantView(**tenant.model_dump(), role=role)
