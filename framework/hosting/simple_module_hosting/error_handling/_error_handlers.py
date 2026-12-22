"""Framework-wide exception handlers that render Inertia error pages."""

from __future__ import annotations

import logging

from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from simple_module_core.access.permission_denied import PermissionDenied
from simple_module_core.runtime.exceptions import NotFoundError
from simple_module_core.web.body_limits import BODY_TOO_LARGE_DETAIL
from simple_module_core.web.rate_limit import RATE_LIMITED_DETAIL
from simple_module_inertia import errors_from_validation, is_inertia_request
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from simple_module_hosting.auth.signed_url_denied import SignedUrlDenied
from simple_module_hosting.auth.token_guard import (
    SIGNED_URL_HEADERS_STATE_KEY,
    SIGNED_URL_RESPONSE_HEADERS,
)
from simple_module_hosting.error_handling._error_negotiation import _wants_json
from simple_module_hosting.error_handling._error_page import (
    render_error_page,
    should_expose_permission,
)
from simple_module_hosting.error_handling.sanitization import sanitize_error_payload
from simple_module_hosting.error_handling.validation_messages import request_message_formatter
from simple_module_hosting.frontend.inertia_utils import redirect_back_with_errors
from simple_module_hosting.observability._observability import CorrelationIdMiddleware

logger = logging.getLogger(__name__)

_INERTIA_ERROR_STATUSES = frozenset({401, 403, 404, 413, 419, 422, 429, 500, 503})
_FORM_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


async def http_exception_handler(request: Request, exc: HTTPException) -> Response:
    # Preserve exception headers (WWW-Authenticate, Retry-After, ...) the way
    # FastAPI's stock handler does — on the rendered page as well as the JSON
    # body, since both answer with the same status.
    headers = getattr(exc, "headers", None)
    detail = sanitize_error_payload(exc.detail)
    required: str | None = None
    if isinstance(exc, PermissionDenied):
        if should_expose_permission(request):
            required = exc.permission
        else:
            # Redact both default and custom details when permission exposure
            # is disabled so no permission string leaks into JSON or HTML props.
            detail = "Forbidden"
    if exc.status_code in _INERTIA_ERROR_STATUSES and not _wants_json(request):
        message = str(detail) if detail else ""
        reason: str | None = None
        if isinstance(exc, SignedUrlDenied):
            # The page words it for a person; the detail stays for API clients.
            message, reason = "", exc.reason
        elif detail in (RATE_LIMITED_DETAIL, BODY_TOO_LARGE_DETAIL):
            message = ""
        return await render_error_page(request, exc.status_code, message, headers, required, reason)
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": detail},
        headers=headers,
    )


async def not_found_error_handler(request: Request, exc: NotFoundError) -> Response:
    if _wants_json(request):
        return JSONResponse(status_code=404, content={"detail": sanitize_error_payload(str(exc))})
    return await render_error_page(request, 404, str(exc))


async def request_validation_error_handler(
    request: Request, exc: RequestValidationError
) -> Response:
    """Return an Inertia error page for browser requests with invalid params.

    Same negotiation rule as 403/404/500 (``_wants_json``), so one request
    never sees two different error shapes depending on the error class.

    An Inertia form submission whose *body* is invalid is the exception: like
    a hand-written ``redirect_back_with_errors``, it goes back to the form with
    one message per field, so ``useForm`` shows them in place. Invalid path,
    query or header values keep the error page: no form field can show them,
    and a GET redirected back could loop.
    """
    if request.method in _FORM_METHODS and is_inertia_request(request.scope):
        body_errors = [error for error in exc.errors() if tuple(error["loc"][:1]) == ("body",)]
        if body_errors:
            # Only body errors: a bad path/query value alongside them is no form field.
            errors = errors_from_validation(
                body_errors, request_source=True, message=request_message_formatter(request)
            )
            return redirect_back_with_errors(request, errors)
    if _wants_json(request):
        return JSONResponse(
            status_code=422,
            content={"detail": sanitize_error_payload(jsonable_encoder(exc.errors()))},
        )
    return await render_error_page(request, 422, "The requested URL contains invalid parameters.")


async def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    logger.exception("Unhandled exception: %s", exc)
    if _wants_json(request):
        response: Response = JSONResponse(
            status_code=500, content={"detail": "Internal Server Error"}
        )
    else:
        response = await render_error_page(request, 500, "")
    # A catch-all `Exception` handler runs in Starlette's ServerErrorMiddleware,
    # which wraps *outside* CorrelationIdMiddleware, so the response never
    # passes through it. Without this the 500 — the one response a caller most
    # needs to quote back to support — is the one without the header.
    cid = getattr(request.state, "correlation_id", "")
    if cid:
        response.headers.setdefault(CorrelationIdMiddleware.HEADER, cid)
    if (request.scope.get("state") or {}).get(SIGNED_URL_HEADERS_STATE_KEY):
        for header_name, header_value in SIGNED_URL_RESPONSE_HEADERS.items():
            response.headers[header_name] = header_value
    return response
