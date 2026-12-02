"""The request/task correlation id, shared by every layer.

Lives in core rather than ``simple_module_hosting.observability.logging`` (which re-exports
it) so the db layer can stamp audit records with it without importing the
hosting package (#498).
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Any

MAX_CORRELATION_ID_LENGTH = 128
VALID_CORRELATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:/-]+$")

correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")


def validated_correlation_id(raw: Any) -> str | None:
    """Return *raw* when it is a bounded, safe correlation ID string, else ``None``."""
    if (
        isinstance(raw, str)
        and 0 < len(raw) <= MAX_CORRELATION_ID_LENGTH
        and VALID_CORRELATION_ID_PATTERN.fullmatch(raw) is not None
    ):
        return raw
    return None
