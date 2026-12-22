"""The 403 ``require_tenant()`` raises when a request resolved no tenant."""

from __future__ import annotations

from fastapi import HTTPException

__all__ = ["TENANT_REQUIRED_DETAIL", "TenantRequired"]

TENANT_REQUIRED_DETAIL = "tenant_required"


class TenantRequired(HTTPException):
    """A 403 ``tenant_required`` that a module may answer differently on a page.

    Still an ``HTTPException``, so a host without a handler for it returns the
    plain 403. A module that owns the "pick an organisation" screen (``tenants``)
    registers a handler for this class to redirect a signed-in user's page
    request there instead. Only the default ``require_tenant()`` raises it.
    """

    def __init__(self) -> None:
        super().__init__(status_code=403, detail=TENANT_REQUIRED_DETAIL)
