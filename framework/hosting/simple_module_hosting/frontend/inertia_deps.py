"""Lazy Inertia dependency that resolves from app state at request time."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from simple_module_inertia import INERTIA_HEADER, Inertia, is_inertia_request

from simple_module_hosting.auth.token_guard import GATE_PAGE, mark_token_gate
from simple_module_hosting.frontend._inertia_shared import resolve_inertia_shared

SESSION_CLEAR_HISTORY_KEY = "_inertia_clear_history"


def apply_inertia_history_policy(request: Request, inertia: Inertia) -> None:
    """Apply one-shot post-logout history clearing and authenticated encryption."""
    session = request.scope.get("session")
    if isinstance(session, dict) and session.pop(SESSION_CLEAR_HISTORY_KEY, False):
        inertia.clear_history()
    if getattr(request.state, "user", None) is not None:
        inertia.encrypt_history()


async def get_inertia(request: Request) -> Inertia:
    """Resolve the Inertia instance from the app's configured dependency.

    This allows view endpoints to declare ``inertia: InertiaDep`` without
    needing the Inertia config at import time.
    """
    inertia_dep = request.app.state.inertia_dependency
    inertia = inertia_dep(request, None)

    shared = await resolve_inertia_shared(request)
    if shared:
        inertia.share(**shared)
    apply_inertia_history_policy(request, inertia)

    return inertia


# A route rendering a page refuses API tokens even behind a permission gate
# (``token_guard``): its props are a second, unscoped read API.
mark_token_gate(get_inertia, GATE_PAGE)

InertiaDep = Annotated[Inertia, Depends(get_inertia)]


# Re-exported so modules detect an Inertia visit the same way the adapter does and
# can await the layout props, without importing private hosting modules.
__all__ = [
    "INERTIA_HEADER",
    "SESSION_CLEAR_HISTORY_KEY",
    "InertiaDep",
    "apply_inertia_history_policy",
    "get_inertia",
    "is_inertia_request",
    "resolve_inertia_shared",
]
