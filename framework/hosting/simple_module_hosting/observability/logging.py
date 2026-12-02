"""Structured logging — JSON formatter, correlation IDs, and setup helper."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from simple_module_core.runtime.context import sm_context
from simple_module_core.runtime.correlation import correlation_id

from simple_module_hosting.observability.sentry_scrub_text import (
    REDACTED,
    is_sensitive_key,
    scrub_text,
)

RESERVED_LOG_RECORD_KEYS: frozenset[str] = frozenset(logging.makeLogRecord({}).__dict__) | {
    "message",
    "asctime",
}
_STANDARD_JSON_KEYS: frozenset[str] = frozenset(
    {"timestamp", "level", "logger", "message", "correlation_id", "exception"}
)


def scrub_public_context(
    public: Mapping[str, Any], *, extra_reserved: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """Return a scrubbed copy of *public* safe for logs and Sentry contexts."""
    blocked = RESERVED_LOG_RECORD_KEYS | extra_reserved
    scrubbed: dict[str, Any] = {}
    for key, value in public.items():
        if key in blocked or scrub_text(key) != key:
            continue
        if is_sensitive_key(key):
            scrubbed[key] = REDACTED
        elif isinstance(value, str):
            scrubbed[key] = scrub_text(value)
        else:
            scrubbed[key] = value
    return scrubbed


class _CorrelationIdFilter(logging.Filter):
    """Inject the current correlation ID into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = correlation_id.get("")
        return True


class JsonFormatter(logging.Formatter):
    """Emit log records as single-line JSON objects.

    Standard fields: timestamp, level, logger, message, correlation_id.
    Extra keys (method, path, status_code, duration_ms, client_ip, user_id)
    are included when present on the record.
    """

    _EXTRA_KEYS = (
        "method",
        "path",
        "status_code",
        "duration_ms",
        "client_ip",
        "user_id",
        "operation",
        "entity",
        "entity_id",
        "db_duration_ms",
        # Bound by log filters on Celery / job-runner workers.
        "task_id",
        "task_name",
    )

    def format(self, record: logging.LogRecord) -> str:
        log_obj: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", ""),
        }

        if sm_context.public:
            log_obj.update(
                scrub_public_context(sm_context.public, extra_reserved=_STANDARD_JSON_KEYS)
            )

        for key in self._EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                log_obj[key] = value

        if record.exc_info and record.exc_info[0] is not None:
            log_obj["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_obj, default=str)


_TEXT_FORMAT = "%(asctime)s %(levelname)-8s [%(correlation_id)s] %(name)s — %(message)s"


def setup_logging(*, level: str = "INFO", json_format: bool = True) -> None:
    """Configure the root logger for structured output.

    Parameters
    ----------
    level:
        Log level name (DEBUG, INFO, WARNING, …).
    json_format:
        When *True* (the default) emit JSON lines; otherwise use a
        human-readable text format that still includes the correlation ID.
    """
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)

    if json_format:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(_TEXT_FORMAT))

    handler.addFilter(_CorrelationIdFilter())

    root.addHandler(handler)
