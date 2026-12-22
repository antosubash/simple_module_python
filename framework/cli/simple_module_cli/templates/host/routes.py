"""Host-level routes that don't belong to any module.

Keeps the public landing at ``/`` decoupled from any plugin module —
``dashboard`` can move, get renamed, or be removed without breaking the
front door. A fresh scaffold lands on this page so the Quickstart's
"visit http://localhost:8000" promise is honoured even before any
module is installed.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from simple_module_core.modules.app_state import get_auth_provider
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse

router = APIRouter()


@router.get("/", response_model=None, include_in_schema=False)
async def landing(request: Request, inertia: InertiaDep) -> InertiaResponse:
    """Public landing page — no auth required."""
    is_authenticated = getattr(request.state, "user", None) is not None
    # The active auth provider owns the sign-in URL (Users, OIDC and Keycloak
    # differ); the post-login "home" link is the shared ``homeUrl`` prop.
    provider = get_auth_provider(request.app)
    login_url = provider.get_login_url(request) if provider is not None else None
    return await inertia.render(
        "Landing",
        {
            "isAuthenticated": is_authenticated,
            "loginUrl": login_url,
            # The developer "Next steps" card is for local work, not for visitors.
            "isDevelopment": request.app.state.sm.settings.environment == "development",
        },
    )
