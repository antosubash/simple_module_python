"""FastAPI dependency and URL builders for HMAC-signed URLs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from simple_module_core.access.tenancy import request_tenant_id
from simple_module_core.modules.app_state import get_host_services, get_services
from simple_module_core.runtime.signed_urls import (
    DEFAULT_MAX_TTL,
    QueryParams,
    SignedUrlError,
    SignedUrlVerification,
    sign_temporary_url,
    sign_url,
    verify_signed_url,
)
from simple_module_core.web.redirect_safety import safe_next_or_none

from simple_module_hosting.auth.signed_url_denied import SignedUrlDenied
from simple_module_hosting.auth.token_guard import (
    GATE_SIGNED_URL,
    SIGNED_URL_HEADERS_STATE_KEY,
    SIGNED_URL_RESPONSE_HEADERS,
    _refuse_token,
)
from simple_module_hosting.pipeline.public_urls import public_origin, trusted_request_origin

if TYPE_CHECKING:
    from fastapi import FastAPI


def _resolve_signing_secrets(app: FastAPI | None) -> tuple[str, ...]:
    if app is None:
        raise RuntimeError("No FastAPI app available to resolve signing secrets")
    sm = get_services(app)
    settings = getattr(sm, "settings", None)
    if settings is None:
        host = get_host_services(app)
        settings = getattr(host, "settings", None)
    if settings is None:
        raise RuntimeError("No application settings available to resolve signing secrets")

    primary = getattr(settings, "secret_key", None)
    if not isinstance(primary, str) or not primary.strip():
        raise RuntimeError("Application secret_key is missing or blank")
    candidates: list[str] = [primary]
    previous = getattr(settings, "previous_secret_keys", ())
    if isinstance(previous, str):
        previous = (previous,)
    for item in previous or ():
        if isinstance(item, str) and item.strip():
            candidates.append(item)
    return tuple(candidates)


def resolve_signed_url_origin(
    *,
    request: Request | None = None,
    app: FastAPI | None = None,
    origin: str = "",
) -> str:
    """Resolve the public origin for a signed URL without trusting raw Host headers.

    Precedence: explicit *origin* override -> configured ``host.public_base_url``
    -> allowlisted ``trusted_request_origin(request)`` -> ``""`` (relative path).
    """
    target_app = app or (request.app if request is not None else None)
    host_settings = (
        getattr(get_host_services(target_app), "settings", None) if target_app is not None else None
    )
    configured = public_origin(host_settings, override=origin)
    if configured:
        return configured
    if request is not None:
        trusted = trusted_request_origin(request)
        if trusted:
            return trusted
    return ""


def _apply_root_path(path: str, request: Request | None, *, has_query: bool) -> str:
    if request is None:
        return path
    root_path = (request.scope.get("root_path") or "").rstrip("/")
    if not root_path:
        return path
    path_only = urlsplit(path).path if has_query else path
    if path_only == root_path or path_only.startswith(f"{root_path}/"):
        return path
    return f"{root_path}{path}"


def _prepare_target(
    path: str,
    *,
    request: Request | None,
    app: FastAPI | None,
    origin: str,
    secret: str | None,
    tenant_id: str | None,
    bind_tenant: bool,
    require_origin: bool,
) -> tuple[str, str, str | None]:
    parts = urlsplit(path)
    if parts.scheme or parts.netloc:
        raise ValueError("Pass a relative path and use origin= or public_base_url for the host")
    normalized_path = path if path.startswith("/") else f"/{path}"
    if safe_next_or_none(normalized_path) is None:
        raise ValueError("Signed URL path must be a safe same-site relative path")
    normalized_path = _apply_root_path(normalized_path, request, has_query=True)
    resolved_origin = resolve_signed_url_origin(request=request, app=app, origin=origin)
    if require_origin and not resolved_origin:
        raise RuntimeError(
            "No public origin for this signed URL: set SM_PUBLIC_BASE_URL (host.public_base_url) "
            "or pass origin="
        )
    target_url = f"{resolved_origin}{normalized_path}" if resolved_origin else normalized_path

    target_app = app or (request.app if request is not None else None)
    resolved_secret = secret if secret is not None else _resolve_signing_secrets(target_app)[0]
    resolved_tenant = (
        tenant_id
        if tenant_id is not None
        else (request_tenant_id(request) if bind_tenant and request is not None else None)
    )
    return target_url, resolved_secret, resolved_tenant


def build_signed_url(
    path: str,
    *,
    purpose: str,
    request: Request | None = None,
    app: FastAPI | None = None,
    params: QueryParams | None = None,
    method: str = "GET",
    tenant_id: str | None = None,
    bind_tenant: bool = True,
    origin: str = "",
    require_origin: bool = False,
    secret: str | None = None,
) -> str:
    """Build a permanent signed URL using the app's trusted public origin and secret.

    ``require_origin=True`` raises instead of returning a bare path: use it for links
    that leave the site, such as in an email.
    """
    target_url, resolved_secret, resolved_tenant = _prepare_target(
        path,
        request=request,
        app=app,
        origin=origin,
        secret=secret,
        tenant_id=tenant_id,
        bind_tenant=bind_tenant,
        require_origin=require_origin,
    )
    return sign_url(
        target_url,
        secret=resolved_secret,
        purpose=purpose,
        method=method,
        tenant_id=resolved_tenant,
        params=params,
    )


def build_temporary_signed_url(
    path: str,
    *,
    purpose: str,
    expires_in: timedelta | int | float | None = None,
    expires_at: datetime | None = None,
    max_ttl: timedelta | None = DEFAULT_MAX_TTL,
    request: Request | None = None,
    app: FastAPI | None = None,
    params: QueryParams | None = None,
    method: str = "GET",
    tenant_id: str | None = None,
    bind_tenant: bool = True,
    origin: str = "",
    require_origin: bool = False,
    secret: str | None = None,
    now: datetime | None = None,
) -> str:
    """Build a temporary signed URL; ``require_origin`` as in :func:`build_signed_url`."""
    target_url, resolved_secret, resolved_tenant = _prepare_target(
        path,
        request=request,
        app=app,
        origin=origin,
        secret=secret,
        tenant_id=tenant_id,
        bind_tenant=bind_tenant,
        require_origin=require_origin,
    )
    return sign_temporary_url(
        target_url,
        secret=resolved_secret,
        purpose=purpose,
        expires_in=expires_in,
        expires_at=expires_at,
        max_ttl=max_ttl,
        method=method,
        tenant_id=resolved_tenant,
        params=params,
        now=now,
    )


class RequiresSignedUrl:
    """FastAPI dependency that verifies an HMAC-signed request URL.

    Marks the route with :data:`GATE_SIGNED_URL` so ``SM031`` treats it as
    explicitly guarded and ``token_guard`` refuses/demotes ambient API tokens.
    Sets ``Referrer-Policy: no-referrer`` and ``Cache-Control: private, no-store``
    on every response served through this dependency.
    """

    __sm_token_gate__ = GATE_SIGNED_URL

    def __init__(
        self,
        purpose: str,
        *,
        methods: tuple[str, ...] = ("GET",),
        bind_tenant: bool = True,
        allow_permanent: bool = False,
        secrets_provider: Callable[[Request], Sequence[str]] | None = None,
    ) -> None:
        if not isinstance(purpose, str) or not purpose.strip():
            raise ValueError("Signed URL purpose must not be blank")
        normalized_methods = tuple(m.strip().upper() for m in methods if m.strip())
        if not normalized_methods:
            raise ValueError("RequiresSignedUrl requires at least one HTTP method")
        self.purpose = purpose
        self.methods = normalized_methods
        self.bind_tenant = bind_tenant
        self.allow_permanent = allow_permanent
        self._secrets_provider = secrets_provider

    async def __call__(self, request: Request, response: Response) -> SignedUrlVerification:
        for header_name, header_value in SIGNED_URL_RESPONSE_HEADERS.items():
            response.headers[header_name] = header_value
        request.scope.setdefault("state", {})[SIGNED_URL_HEADERS_STATE_KEY] = True

        # Refuses ambient API tokens on non-public routes (403) and demotes them
        # to anonymous on public routes before tenant binding or verification.
        await _refuse_token(request)

        method = request.method.upper()
        if method not in self.methods:
            raise HTTPException(
                status_code=403,
                detail="HTTP method not allowed for this signed URL",
                headers=SIGNED_URL_RESPONSE_HEADERS,
            )

        tenant_id = request_tenant_id(request) if self.bind_tenant else None
        secrets = (
            self._secrets_provider(request)
            if self._secrets_provider is not None
            else _resolve_signing_secrets(request.app)
        )
        raw_query = request.scope.get("query_string", b"")
        query_str = raw_query.decode("latin-1") if isinstance(raw_query, bytes) else str(raw_query)
        public_path = _apply_root_path(request.scope.get("path", "/"), request, has_query=False)
        try:
            return verify_signed_url(
                secrets=secrets,
                purpose=self.purpose,
                method=method,
                tenant_id=tenant_id,
                allow_permanent=self.allow_permanent,
                path=public_path,
                query=query_str,
            )
        except SignedUrlError as exc:
            raise SignedUrlDenied(exc) from None


__all__ = [
    "SIGNED_URL_RESPONSE_HEADERS",
    "RequiresSignedUrl",
    "SignedUrlDenied",
    "build_signed_url",
    "build_temporary_signed_url",
    "resolve_signed_url_origin",
]
