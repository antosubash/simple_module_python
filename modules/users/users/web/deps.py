"""Public dependencies and the FastAPIUsers instance.

Cookie transport and auth backend are constructed at import time with
dev-safe defaults (cookie_secure=False, dev cookie name). UsersModule.on_startup
overrides the cookie params from the real UsersSettings once app.state is
populated — CookieTransport's cookie fields are mutable on the instance.

The singleton is here rather than in register_routes because
``current_active_user`` and ``current_superuser`` are decorator-factories
that must be resolvable at import time for route-handler signatures.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import TYPE_CHECKING

from auth.web.deps import CurrentUser
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.routing import APIRoute
from fastapi_users import FastAPIUsers
from fastapi_users import exceptions as fu_exceptions
from simple_module_core.eventing.events import EventBus
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from users.accounts.backend import build_auth_backend, build_cookie_transport
from users.accounts.db_adapter import (
    UserDatabaseWithRoles,
    get_access_token_db,
    get_user_db,
)
from users.accounts.manager import UserManager, get_user_manager
from users.models import User

if TYPE_CHECKING:
    from users.admin.service import UserService

# Dev-safe singleton — UsersModule patches cookie params at startup.
_cookie_transport = build_cookie_transport(
    cookie_name="sm_auth",
    cookie_max_age_seconds=60 * 60 * 24 * 14,
    cookie_secure=False,  # host flips True in production via register_routes
    cookie_samesite="lax",
)
auth_backend = build_auth_backend(_cookie_transport)

fastapi_users = FastAPIUsers[User, uuid.UUID](get_user_manager, [auth_backend])

current_active_user = fastapi_users.current_user(active=True)
current_superuser = fastapi_users.current_user(active=True, superuser=True)


async def get_current_local_user(
    principal: CurrentUser,
    user_manager: UserManager = Depends(get_user_manager),
) -> User:
    """Load the local account authenticated by the session or bearer provider."""
    try:
        user = await user_manager.get(user_manager.parse_id(principal.id))
    except (fu_exceptions.UserNotExists, fu_exceptions.InvalidID):
        raise HTTPException(status_code=401, detail="Not authenticated") from None
    if not user.is_active or user.disabled_at is not None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


async def get_mailer(request: Request):
    """Return the mailer from app.state.users (built in UsersModule.on_startup)."""
    return request.app.state.users.mailer


async def get_event_bus(request: Request) -> EventBus:
    """Return the event bus from app.state.sm."""
    return request.app.state.sm.event_bus


async def get_user_service(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user_manager: UserManager = Depends(get_user_manager),
) -> UserService:
    from users.admin.service import UserService

    actor = getattr(request.state, "user", None)
    if actor is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return UserService(db, user_manager, request.app, actor=actor, request=request)


_NULL_JSON_AUTH_PATHS: frozenset[str] = frozenset(
    {"/forgot-password", "/reset-password", "/request-verify-token"}
)


def type_null_json_responses(
    router: APIRouter,
    *,
    paths: Collection[str] = _NULL_JSON_AUTH_PATHS,
) -> APIRouter:
    """Declare ``{"type": "null"}`` on named stock fastapi-users routes that return ``None``.

    ``fastapi-users`` leaves ``response_model`` unset on endpoints such as
    ``/forgot-password``, ``/reset-password`` and ``/request-verify-token`` even
    though they return ``None`` (JSON ``null``). FastAPI then emits an empty
    ``application/json`` schema ``{}``, which ``smpy gen`` flags as an untyped
    response (#1348). Scoping to explicit ``paths`` prevents accidentally
    labelling a raw ``Response`` route as JSON ``null``.
    """
    target_paths = set(paths)
    for route in router.routes:
        if (
            isinstance(route, APIRoute)
            and route.path in target_paths
            and route.response_field is None
        ):
            code = route.status_code or 200
            route.responses.setdefault(
                code,
                {
                    "description": "Successful Response",
                    "content": {"application/json": {"schema": {"type": "null"}}},
                },
            )
    return router


__all__ = [
    "UserDatabaseWithRoles",
    "UserManager",
    "auth_backend",
    "current_active_user",
    "current_superuser",
    "fastapi_users",
    "get_access_token_db",
    "get_current_local_user",
    "get_event_bus",
    "get_mailer",
    "get_user_db",
    "get_user_manager",
    "get_user_service",
    "type_null_json_responses",
]
