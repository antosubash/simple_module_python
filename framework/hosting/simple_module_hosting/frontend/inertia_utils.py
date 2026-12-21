"""Shared Inertia utilities for form-action view endpoints."""

from __future__ import annotations

from fastapi import Request
from pydantic import ValidationError
from simple_module_inertia import errors_from_validation, scope_errors
from starlette.responses import RedirectResponse

from simple_module_hosting.error_handling.sanitization import sanitize_error_payload
from simple_module_hosting.error_handling.validation_messages import (
    request_message_formatter,
    validation_message,
)
from simple_module_hosting.pipeline.redirects import safe_referer_or_root

SESSION_ERRORS_KEY = "_errors"


def validation_errors_to_dict(
    exc: ValidationError, request: Request | None = None
) -> dict[str, str]:
    """Return the first validation message for each top-level form field.

    Pass ``request`` to get the messages in the visitor's language; without it
    they are Pydantic's English ones. An error of no single field, such as one
    from a ``model_validator``, is under ``general``.
    """
    message = (
        request_message_formatter(request)
        if request is not None
        else lambda error: validation_message(error, None)
    )
    return errors_from_validation(exc.errors(), message=message)


def redirect_back_with_errors(request: Request, errors: dict[str, str]) -> RedirectResponse:
    """Store validation errors in the session and redirect to the referring page.

    Uses ``safe_referer_or_root`` to reject attacker-controlled Referer values
    (cross-origin URLs) — otherwise this becomes a reflected open redirect
    accessible to any attacker who can trigger a form validation error.
    With an ``X-Inertia-Error-Bag`` header the errors nest under that bag."""
    bag = request.headers.get("X-Inertia-Error-Bag")
    request.session[SESSION_ERRORS_KEY] = sanitize_error_payload(scope_errors(errors, bag))
    return RedirectResponse(safe_referer_or_root(request), status_code=303)
