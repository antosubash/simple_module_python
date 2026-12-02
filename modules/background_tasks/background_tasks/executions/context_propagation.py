"""Propagate ``correlation_id`` and scrubbed ``sm_context.public`` across Celery and Outbox.

Authority headers (``sm_tenant_id`` and ``sm_owner_id``) are owned exclusively
by :mod:`background_tasks.executions.tenant_context` and are never written or
overridden here. ``sm_context.hidden`` is never serialized.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Mapping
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
from simple_module_core.runtime.correlation import correlation_id, validated_correlation_id
from simple_module_core.runtime.memo import suspend_request_memo_scope
from simple_module_hosting.observability.logging import RESERVED_LOG_RECORD_KEYS
from simple_module_hosting.observability.sentry_scrub_text import is_sensitive_key, scrub_text

from background_tasks.executions.tenant_context import header_of_request

CORRELATION_ID_HEADER = "sm_correlation_id"
PUBLIC_CONTEXT_HEADER = "sm_context"
OUTBOX_CONTEXT_KEY = "__sm_context__"
_OUTBOX_ENVELOPE_KEY = "__sm_envelope__"
_OUTBOX_ENVELOPE_VERSION = 1
_TASK_IDENTITY_KEYS: frozenset[str] = frozenset({"task_id", "task_name"})

_BLOCKED_KEYS = RESERVED_AUTHORITY_KEYS | RESERVED_LOG_RECORD_KEYS


def _fits_public_caps(candidate: Mapping[str, Primitive]) -> bool:
    if len(candidate) > MAX_PUBLIC_KEYS:
        return False
    try:
        encoded = json.dumps(candidate, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        return False
    return len(encoded) <= MAX_PUBLIC_BYTES


def _try_insert_public(
    clean: dict[str, Primitive], key: Any, value: Any
) -> tuple[dict[str, Primitive], bool]:
    if not isinstance(key, str) or not key or not isinstance(value, str | int | float | bool):
        return clean, False
    candidate = {**clean, key: value}
    if _fits_public_caps(candidate):
        return candidate, True
    return clean, False


def scrub_propagated_public(
    raw: Mapping[str, Any] | None,
    *,
    base: Mapping[str, Primitive] | None = None,
) -> dict[str, Primitive]:
    """Filter and scrub a public context mapping for cross-process propagation.

    Drops reserved authority keys, LogRecord attribute names, sensitive keys,
    credential-shaped keys, non-primitive values, and entries exceeding the
    public key/byte caps. When *base* is provided (e.g. ``task_id`` /
    ``task_name``), those keys are reserved first (even if an oversized value is
    dropped) and *raw* fills only the remaining budget.
    """
    clean: dict[str, Primitive] = {}
    reserved_base: set[str] = set()
    if base:
        for key, value in base.items():
            if isinstance(key, str) and key:
                reserved_base.add(key)
            clean, _ = _try_insert_public(clean, key, value)
    if not raw:
        return clean
    for key, value in raw.items():
        if not isinstance(key, str) or not key or key in clean or key in reserved_base:
            continue
        if key in _BLOCKED_KEYS or is_sensitive_key(key) or scrub_text(key) != key:
            continue
        if len(clean) >= MAX_PUBLIC_KEYS:
            break
        scrubbed_value: Any = scrub_text(value) if isinstance(value, str) else value
        clean, _ = _try_insert_public(clean, key, scrubbed_value)
    return clean


def _decode_header_public(raw: Any) -> dict[str, Primitive]:
    if isinstance(raw, str):
        try:
            if len(raw.encode("utf-8")) > MAX_PUBLIC_BYTES * 2:
                return {}
            parsed = json.loads(raw)
        except (TypeError, ValueError, UnicodeEncodeError):
            return {}
        return scrub_propagated_public(parsed) if isinstance(parsed, Mapping) else {}
    if isinstance(raw, Mapping):
        return scrub_propagated_public(raw)
    return {}


def stamp_context(headers: dict[str, Any] | None) -> None:
    """Attach validated ``correlation_id`` and JSON ``sm_context.public`` onto Celery headers."""
    if headers is None:
        return
    active_cid = validated_correlation_id(correlation_id.get(""))
    if active_cid is not None:
        headers[CORRELATION_ID_HEADER] = active_cid
    elif CORRELATION_ID_HEADER in headers:
        existing_cid = validated_correlation_id(headers[CORRELATION_ID_HEADER])
        if existing_cid is not None:
            headers[CORRELATION_ID_HEADER] = existing_cid
        else:
            headers.pop(CORRELATION_ID_HEADER, None)

    active_public = scrub_propagated_public(sm_context.public) if sm_context.public else {}
    existing_public = (
        _decode_header_public(headers[PUBLIC_CONTEXT_HEADER])
        if PUBLIC_CONTEXT_HEADER in headers
        else {}
    )
    merged = (
        scrub_propagated_public(existing_public, base=active_public)
        if active_public
        else existing_public
    )
    if merged:
        headers[PUBLIC_CONTEXT_HEADER] = json.dumps(merged, separators=(",", ":"), allow_nan=False)
    else:
        headers.pop(PUBLIC_CONTEXT_HEADER, None)


def extract_task_context(task: Any) -> tuple[str | None, dict[str, Primitive]]:
    """Read and validate incoming correlation ID and public context from a Celery task."""
    request = getattr(task, "request", None)
    if request is None:
        return None, {}
    cid = validated_correlation_id(header_of_request(request, CORRELATION_ID_HEADER))
    raw_public = header_of_request(request, PUBLIC_CONTEXT_HEADER)
    public = _decode_header_public(raw_public)
    return cid, public


def _collect_alias_names(alias: Any, names: set[str]) -> None:
    if isinstance(alias, str):
        names.add(alias)
        return
    # Pydantic AliasPath exposes .path (first element is top-level key).
    path = getattr(alias, "path", None)
    if isinstance(path, list | tuple) and path and isinstance(path[0], str):
        names.add(path[0])
        return
    # Pydantic AliasChoices exposes .choices.
    choices = getattr(alias, "choices", None)
    if isinstance(choices, list | tuple):
        for choice in choices:
            _collect_alias_names(choice, names)


def event_wire_names(event_type: type) -> frozenset[str]:
    """Return Python field names and Pydantic wire aliases declared on *event_type*."""
    names: set[str] = set(getattr(event_type, "__dataclass_fields__", ()))
    for field_info in getattr(event_type, "__pydantic_fields__", {}).values():
        for attr in ("alias", "validation_alias"):
            _collect_alias_names(getattr(field_info, attr, None), names)
    return frozenset(names)


def pack_outbox_context(
    payload: dict[str, Any],
    *,
    reserved_fields: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Embed ``correlation_id`` and scrubbed ``sm_context.public`` into an outbox payload."""
    if OUTBOX_CONTEXT_KEY in payload or OUTBOX_CONTEXT_KEY in reserved_fields:
        return payload
    cid = validated_correlation_id(correlation_id.get(""))
    raw_public = (
        {k: v for k, v in sm_context.public.items() if k not in _TASK_IDENTITY_KEYS}
        if sm_context.public
        else {}
    )
    public = scrub_propagated_public(raw_public) if raw_public else {}
    if cid is None and not public:
        return payload
    meta: dict[str, Any] = {_OUTBOX_ENVELOPE_KEY: _OUTBOX_ENVELOPE_VERSION}
    if cid is not None:
        meta["correlation_id"] = cid
    if public:
        meta["public"] = public
    return {**payload, OUTBOX_CONTEXT_KEY: meta}


def unpack_outbox_context(
    payload: dict[str, Any],
    *,
    reserved_fields: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], str | None, dict[str, Primitive]]:
    """Strip embedded context metadata from an outbox payload without mutating it."""
    if OUTBOX_CONTEXT_KEY in reserved_fields:
        return payload, None, {}
    raw_meta = payload.get(OUTBOX_CONTEXT_KEY) if isinstance(payload, Mapping) else None
    if (
        not isinstance(raw_meta, Mapping)
        or raw_meta.get(_OUTBOX_ENVELOPE_KEY) != _OUTBOX_ENVELOPE_VERSION
    ):
        return payload, None, {}
    clean_payload = {k: v for k, v in payload.items() if k != OUTBOX_CONTEXT_KEY}
    cid = validated_correlation_id(raw_meta.get("correlation_id"))
    raw_public = raw_meta.get("public")
    public = scrub_propagated_public(raw_public) if isinstance(raw_public, Mapping) else {}
    return clean_payload, cid, public


@contextmanager
def restored_outbox_context(cid: str | None, public: Mapping[str, Primitive]) -> Generator[None]:
    """Run an outbox handler with its publisher's correlation ID and public context.

    Preserves the active worker's ``task_id`` / ``task_name`` so retained logs
    emitted during delivery stay linked to the dispatcher task.
    """
    dispatcher_task_fields = {
        k: v for k, v in sm_context.public.items() if k in _TASK_IDENTITY_KEYS
    }
    merged_public = scrub_propagated_public(public, base=dispatcher_task_fields)
    cid_token = correlation_id.set(cid or "")
    try:
        with (
            suspend_request_memo_scope(),
            execution_context(public=merged_public or None, inherit=False),
        ):
            yield
    finally:
        correlation_id.reset(cid_token)


def bind_current_context[T](fn: Callable[[], T]) -> Callable[[], T]:
    """Capture current correlation ID and scrubbed public context for deferred publishes."""
    cid = validated_correlation_id(correlation_id.get("")) or ""
    public = scrub_propagated_public(sm_context.public) if sm_context.public else {}

    def wrapped() -> T:
        cid_token = correlation_id.set(cid)
        try:
            with execution_context(public=public or None, inherit=False):
                return fn()
        finally:
            correlation_id.reset(cid_token)

    return wrapped


__all__ = [
    "CORRELATION_ID_HEADER",
    "OUTBOX_CONTEXT_KEY",
    "PUBLIC_CONTEXT_HEADER",
    "bind_current_context",
    "event_wire_names",
    "extract_task_context",
    "pack_outbox_context",
    "restored_outbox_context",
    "scrub_propagated_public",
    "stamp_context",
    "unpack_outbox_context",
    "validated_correlation_id",
]
