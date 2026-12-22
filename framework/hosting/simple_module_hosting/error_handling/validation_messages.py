"""End-user wording for Pydantic errors shown in forms.

Pydantic's own text ("String should have at least 1 character", "Value error,
...") is written for developers and is always English. The common error types
map to ``ui.validation.*``; any other error keeps its message, without the
prefix Pydantic puts before a validator's own text. The browser does the same
for JSON 422 bodies in ``packages/ui/src/lib/validation-messages.ts``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from fastapi import Request
from simple_module_core.localization.i18n import Translator

# type -> (key, name of the ctx entry the text needs)
_KEYS: dict[str, tuple[str, str | None]] = {
    "missing": ("required", None),
    "greater_than": ("greater_than", "gt"),
    "greater_than_equal": ("greater_than_equal", "ge"),
    "less_than": ("less_than", "lt"),
    "less_than_equal": ("less_than_equal", "le"),
    "int_parsing": ("integer", None),
    "int_type": ("integer", None),
    "int_from_float": ("integer", None),
    "float_parsing": ("number", None),
    "float_type": ("number", None),
    "decimal_parsing": ("number", None),
    "decimal_type": ("number", None),
    "bool_parsing": ("boolean", None),
    "string_too_short": ("string_too_short", "min_length"),
    "string_too_long": ("string_too_long", "max_length"),
    "too_short": ("too_short", "min_length"),
    "too_long": ("too_long", "max_length"),
    "date_parsing": ("date", None),
    "date_type": ("date", None),
    "date_from_datetime_parsing": ("date", None),
    "datetime_parsing": ("datetime", None),
    "datetime_type": ("datetime", None),
    "datetime_from_date_parsing": ("datetime", None),
    "url_parsing": ("url", None),
    "url_scheme": ("url_scheme", "expected_schemes"),
    "literal_error": ("choice", "expected"),
    "enum": ("choice", "expected"),
    "json_invalid": ("json", None),
}
_PREFIXES = ("Value error, ", "Assertion failed, ")
_OR = re.compile(r"(?<=['\d]) or (?=['\d-])")
_EMAIL = "value is not a valid email address"


def _is_blank(error: Mapping[str, Any], kind: str) -> bool:
    """Nothing was entered, whatever type the field expected."""
    min_length = (error.get("ctx") or {}).get("min_length")
    if kind in ("string_too_short", "too_short") and min_length == 1:
        return True
    if "input" not in error or not kind.endswith(("_parsing", "_type")):
        return False
    return error["input"] is None or error["input"] == ""


def validation_message(error: Mapping[str, Any], translate: Callable[..., str] | None) -> str:
    """The text a person filling in the form should see for one Pydantic error."""
    message = str(error["msg"])
    for prefix in _PREFIXES:
        message = message.removeprefix(prefix)
    if translate is None:
        return message
    kind = str(error.get("type", ""))
    limit = None
    if _is_blank(error, kind):
        key = "required"
    elif kind == "value_error" and message.startswith(_EMAIL):
        key = "required" if error.get("input") == "" else "email"
    elif kind in _KEYS:
        key, context = _KEYS[kind]
        limit = (error.get("ctx") or {}).get(context) if context else None
        if context and limit is None:
            return message
    else:
        return message
    full_key = f"ui.validation.{key}"
    # Pydantic joins choices with an English "or": "'a', 'b' or 'c'".
    expected = _OR.sub(", ", str(limit))
    text = translate(full_key, limit=limit, expected=expected)
    return message if text == full_key else text  # a host catalog without the key


def request_message_formatter(request: Request | None) -> Callable[[Mapping[str, Any]], str]:
    """:func:`validation_message` in the request's language; Pydantic's text without a request."""
    sm = getattr(request.app.state, "sm", None) if request is not None else None
    registry = getattr(sm, "i18n_registry", None)
    if request is None or sm is None or registry is None:
        return lambda error: validation_message(error, None)
    default = sm.settings.i18n_default_locale
    locale = getattr(request.state, "locale", default)
    translator = Translator(registry, locale=locale, default_locale=default)
    return lambda error: validation_message(error, translator.t)
