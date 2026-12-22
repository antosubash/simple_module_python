"""Apps and requests for the ``ModuleTenancy`` tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode
from simple_module_hosting.pipeline.middleware import TenantMiddleware


def created_app(mode: TenancyMode, *, default: str | None = None) -> FastAPI:
    """An app that answers the way one built by ``create_app`` does."""
    app = FastAPI()
    app.state.sm = SimpleNamespace(tenancy=mode, db=SimpleNamespace(default_tenant_id=default))
    app.state.shop = SimpleNamespace()
    if mode is TenancyMode.MULTI:
        app.add_middleware(TenantMiddleware, header="X-Tenant-ID")
    return app


def request_for(app: Any, *, tenant: str | None = None, user: Any = "u1", **scope: Any) -> Any:
    return SimpleNamespace(app=app, scope=scope, state=SimpleNamespace(tenant_id=tenant, user=user))


MOUNTED = {"app_root_path": "", "root_path": "/child"}
"""The scope keys Starlette's ``Mount`` leaves for a child app at ``/child``."""
