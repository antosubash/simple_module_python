"""Propagate ``correlation_id`` and scrubbed ``sm_context.public`` across Celery and Outbox.

Authority headers (``sm_tenant_id`` and ``sm_owner_id``) are owned exclusively
by :mod:`background_tasks.executions.tenant_context` and are never written or
overridden here. ``sm_context.hidden`` is never serialized.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from typing import Any

from simple_module_core.runtime.context import (
    MAX_PUBLIC_BYTES,
    MAX_PUBLIC_KEYS,
    RESERVED_AUTHORITY_KEYS,
    Primitive,
    execution_context,
    sm_context,
)
from simple_module_core.runtime.correlation import correlation_id
from simple_module_hosting.observability.sentry_scrub_text import is_sensitive_key, scrub_text

from background_tasks.executions.tenant_context import header_of_request

CORRELATION_ID_HEADER = "sm_correlation_id"
PUBLIC_CONTEXT_HEADER = "sm_context"
OUTBOX_CONTEXT_KEY = "__sm_context__"

_MAX_CORRELATION_ID_LENGTH = 128
_VALID_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:/-]+$")
_RESERVED_RECORD_KEYS: frozenset[str] = frozenset(logging.makeLogRecord({}).__dict__) | {
    "message",
    "asctime",
}
_BLOCKED_KEYS = RESERVED_AUTHORITY_KEYS | _RESERVED_RECORD_KEYS


def validated_correlation_id(raw: Any) -> str | None:
    """Return *raw* when it is a bounded, safe correlation ID string, else ``None``."""
    if (
        isinstance(raw, str)
        and 0 < len(raw) <= _MAX_CORRELATION_ID_LENGTH
        and _VALID_CORRELATION_ID.fullmatch(raw) is not None
    ):
        return raw
    return None


def scrub_propagated_public(raw: Mapping[str, Any] | None) -> dict[str, Primitive]:
    """Filter and scrub a public context mapping for cross-process propagation.

    Drops reserved authority keys, LogRecord attribute names, sensitive keys,
    non-primitive values, and entries exceeding the public key/byte caps.
    """
    if not raw:
        return {}
    clean: dict[str, Primitive] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key:
            continue
        if key in _BLOCKED_KEYS or is_sensitive_key(key):
            continue
        if not isinstance(value, str | int | float | bool):
            continue
        scrubbed_value: Primitive = scrub_text(value) if isinstance(value, str) else value
        candidate = {**clean, key: scrubbed_value}
        if len(candidate) > MAX_PUBLIC_KEYS:
            break
        try:
            encoded = json.dumps(candidate, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError):
            continue
        if len(encoded) > MAX_PUBLIC_BYTES:
            continue
        clean = candidate
    return clean


def stamp_context(headers: dict[str, Any] | None) -> None:
    """Attach ``correlation_id`` and scrubbed ``sm_context.public`` onto Celery headers."""
    if headers is None:
        return
    cid = validated_correlation_id(correlation_id.get(""))
    if cid is not None:
        headers.setdefault(CORRELATION_ID_HEADER, cid)
    if sm_context.public:
        scrubbed = scrub_propagated_public(sm_context.public)
        if scrubbed:
            headers.setdefault(PUBLIC_CONTEXT_HEADER, scrubbed)


def extract_task_context(task: Any) -> tuple[str | None, dict[str, Primitive]]:
    """Read and validate incoming correlation ID and public context from a Celery task."""
    request = getattr(task, "request", None)
    if request is None:
        return None, {}
    cid = validated_correlation_id(header_of_request(request, CORRELATION_ID_HEADER))
    raw_public = header_of_request(request, PUBLIC_CONTEXT_HEADER)
    public = scrub_propagated_public(raw_public) if isinstance(raw_public, Mapping) else {}
    return cid, public


def pack_outbox_context(payload: dict[str, Any]) -> dict[str, Any]:
    """Embed ``correlation_id`` and scrubbed ``sm_context.public`` into an outbox payload."""
    cid = validated_correlation_id(correlation_id.get(""))
    public = scrub_propagated_public(sm_context.public) if sm_context.public else {}
    if cid is None and not public:
        return payload
    meta: dict[str, Any] = {}
    if cid is not None:
        meta["correlation_id"] = cid
    if public:
        meta["public"] = public
    return {**payload, OUTBOX_CONTEXT_KEY: meta}


def unpack_outbox_context(
    payload: dict[str, Any],
) -> tuple[dict[str, Any], str | None, dict[str, Primitive]]:
    """Strip embedded context metadata from an outbox payload without mutating it."""
    raw_meta = payload.get(OUTBOX_CONTEXT_KEY) if isinstance(payload, Mapping) else None
    if not isinstance(raw_meta, Mapping):
        return payload, None, {}
    clean_payload = {k: v for k, v in payload.items() if k != OUTBOX_CONTEXT_KEY}
    cid = validated_correlation_id(raw_meta.get("correlation_id"))
    raw_public = raw_meta.get("public")
    public = scrub_propagated_public(raw_public) if isinstance(raw_public, Mapping) else {}
    return clean_payload, cid, public


@contextmanager
def restored_outbox_context(cid: str | None, public: Mapping[str, Primitive]) -> Generator[None]:
    """Run an outbox handler with its publisher's correlation ID and public context."""
    cid_token = correlation_id.set(cid or "")
    try:
        with execution_context(public=public or None, inherit=False):
            yield
    finally:
        correlation_id.reset(cid_token)


__all__ = [
    "CORRELATION_ID_HEADER",
    "OUTBOX_CONTEXT_KEY",
    "PUBLIC_CONTEXT_HEADER",
    "extract_task_context",
    "pack_outbox_context",
    "restored_outbox_context",
    "scrub_propagated_public",
    "stamp_context",
    "unpack_outbox_context",
    "validated_correlation_id",
]
