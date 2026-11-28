"""Public RFC 8628 device authorization endpoints for CLI browser login.

Both endpoints are anonymous (registered via ``register_public_routes``) and
rate-limited per IP. They carry no token-admitting gate, so OpenAPI exports
them with ``x-sm-token: false`` and generated CLIs never expose them as raw
token commands.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from simple_module_core.access.tenancy import tenant_slug
from simple_module_hosting.rate_limit.rate_limit_deps import RateLimit

from api_tokens.contracts.schemas import (
    DeviceStartRequest,
    DeviceStartResponse,
    DeviceTokenRequest,
    DeviceTokenResponse,
)
from api_tokens.core.constants import (
    DEVICE_CODE_EXPIRES_SECONDS,
    DEVICE_POLL_INTERVAL_SECONDS,
    DEVICE_VIEW_URL,
)
from api_tokens.web.deps import DeviceAuthServiceDep, get_secret_key

router = APIRouter(prefix="/device")

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


@router.post(
    "/start",
    response_model=DeviceStartResponse,
    dependencies=[Depends(RateLimit("10/minute", key="ip"))],
)
async def device_start(
    body: DeviceStartRequest,
    request: Request,
    response: Response,
    service: DeviceAuthServiceDep,
) -> DeviceStartResponse:
    """Start a device authorization request and return codes for the CLI."""
    _, device_code, user_code = await service.start(
        client_name=body.client_name,
        hostname=body.hostname,
        tenant_hint=body.tenant,
    )
    origin = str(request.base_url).rstrip("/")
    for header, value in _NO_STORE.items():
        response.headers[header] = value
    return DeviceStartResponse(
        device_code=device_code,
        user_code=user_code,
        verification_uri=f"{origin}{DEVICE_VIEW_URL}",
        expires_in=DEVICE_CODE_EXPIRES_SECONDS,
        interval=DEVICE_POLL_INTERVAL_SECONDS,
    )


@router.post(
    "/token",
    response_model=DeviceTokenResponse,
    dependencies=[Depends(RateLimit("30/minute", key="ip"))],
)
async def device_token(
    body: DeviceTokenRequest,
    request: Request,
    response: Response,
    service: DeviceAuthServiceDep,
) -> DeviceTokenResponse | JSONResponse:
    """Poll for an approved PAT; returns RFC 8628 errors or the token once."""
    result = await service.poll(
        device_code=body.device_code,
        secret_key=get_secret_key(request),
    )
    if result.error is not None:
        payload: dict[str, object] = {
            "error": result.error,
            "error_description": result.error_description or result.error,
        }
        if result.interval is not None:
            payload["interval"] = result.interval
        return JSONResponse(status_code=400, content=payload, headers=_NO_STORE)

    assert result.access_token is not None
    slug = await tenant_slug(request.app, result.tenant_id) if result.tenant_id else None
    for header, value in _NO_STORE.items():
        response.headers[header] = value
    return DeviceTokenResponse(
        access_token=result.access_token,
        token_type="bearer",
        expires_at=result.expires_at,
        tenant_id=result.tenant_id,
        tenant_slug=slug,
    )
