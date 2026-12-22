"""The ``tenant`` shared Inertia prop: active tenant + the user's memberships.

Providers are synchronous, so this reads the resolver's cache only — the
resolver has always populated it earlier in the same request.
"""

from __future__ import annotations

from typing import Any

from simple_module_hosting.pipeline.tenancy import TenancyMode, tenancy_mode
from starlette.requests import Request

from tenants.resolution.host_resolver import subdomain_slug
from tenants.resolution.resolver import cached_memberships


def tenant_shared_props(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if user is None:
        return {}
    cached = cached_memberships(str(user.id))
    memberships = cached or []
    active_id = getattr(request.state, "tenant_id", None)
    active = next((m for m in memberships if m.id == active_id), None)
    props: dict[str, Any] = {
        "tenant": {
            "active": active.model_dump(mode="json") if active else None,
            "memberships": [m.model_dump(mode="json") for m in memberships],
            "suspended": bool(getattr(request.state, "tenant_suspended", False)),
        }
    }
    # No cached memberships means "unknown", not "none": the switcher would offer
    # "create or join" to someone who already belongs to organisations.
    if cached is not None and tenancy_mode(request.app) is TenancyMode.MULTI:
        # A key of its own: pages commonly have a `tenant` prop, and a page prop
        # replaces the shared one, which would make the switcher disappear there.
        choices = [m for m in memberships if m.status == "active"]
        if subdomain_slug(request) is not None:
            # The host name decides here, so the session choice a switch stores has
            # no effect: name the organisation, offer no others.
            choices = [active] if active else []
            if not choices:
                return props
        props["orgSwitcher"] = {
            "activeId": active.id if active else None,
            "organisations": [{"id": m.id, "name": m.name} for m in choices],
        }
    return props
