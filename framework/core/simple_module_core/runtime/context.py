"""Unified per-execution context with public/hidden bags and authority projections.

``sm_context`` exposes an immutable-on-write ``ContextVar``-backed store:

* ``public`` holds bounded primitive metadata (``str | int | float | bool``)
  that is scrubbed and emitted to structured logs, Sentry contexts, Celery
  headers, and outbox rows.
* ``hidden`` holds in-memory per-execution values that are **never** serialized
  to logs, Sentry, Celery headers, or outbox rows.
* ``tenant_id``, ``user_id``, ``all_tenants`` and ``correlation_id`` are
  read-only projections of their authoritative ``ContextVar``s. Writing any
  reserved authority key via :meth:`ExecutionContext.put` raises
  :class:`ValueError`.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from simple_module_core.runtime.correlation import correlation_id

type Primitive = str | int | float | bool

MAX_PUBLIC_KEYS = 32
MAX_PUBLIC_BYTES = 4096

TENANT_HEADER = "sm_tenant_id"
OWNER_HEADER = "sm_owner_id"

RESERVED_AUTHORITY_KEYS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "user_id",
        "all_tenants",
        "correlation_id",
        TENANT_HEADER,
        OWNER_HEADER,
    }
)

_EMPTY_PUBLIC: Mapping[str, Primitive] = MappingProxyType({})
_EMPTY_HIDDEN: Mapping[str, Any] = MappingProxyType({})


def _none_str() -> str | None:
    return None


def _false() -> bool:
    return False


@dataclass(frozen=True)
class _AuthorityReaders:
    tenant_id: Callable[[], str | None] = _none_str
    all_tenants: Callable[[], bool] = _false
    user_id: Callable[[], str | None] = _none_str


_authority_readers = _AuthorityReaders()


def register_authority_readers(
    *,
    tenant_id: Callable[[], str | None] | None = None,
    all_tenants: Callable[[], bool] | None = None,
    user_id: Callable[[], str | None] | None = None,
) -> None:
    """Bind authoritative reader callables (typically from ``simple_module_db``)."""
    global _authority_readers
    _authority_readers = _AuthorityReaders(
        tenant_id=tenant_id if tenant_id is not None else _authority_readers.tenant_id,
        all_tenants=all_tenants if all_tenants is not None else _authority_readers.all_tenants,
        user_id=user_id if user_id is not None else _authority_readers.user_id,
    )


@dataclass(frozen=True)
class ContextSnapshot:
    """Immutable snapshot of the current execution's public and hidden bags."""

    public: Mapping[str, Primitive] = field(default_factory=lambda: _EMPTY_PUBLIC)
    hidden: Mapping[str, Any] = field(default_factory=lambda: _EMPTY_HIDDEN)


_EMPTY_SNAPSHOT = ContextSnapshot()

_current_context: ContextVar[ContextSnapshot] = ContextVar(
    "sm_execution_context", default=_EMPTY_SNAPSHOT
)


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not key:
        raise ValueError("ExecutionContext keys must be non-empty strings")
    if key in RESERVED_AUTHORITY_KEYS:
        raise ValueError(
            f"Cannot write reserved authority key {key!r} to ExecutionContext; "
            "authority values are read-only projections"
        )


def _validate_public(data: Mapping[str, Primitive]) -> Mapping[str, Primitive]:
    if not data:
        return _EMPTY_PUBLIC
    checked: dict[str, Primitive] = {}
    for key, value in data.items():
        _validate_key(key)
        if not isinstance(value, str | int | float | bool):
            raise TypeError(
                f"ExecutionContext public value for {key!r} must be a primitive "
                f"(str | int | float | bool), got {type(value).__name__}"
            )
        checked[key] = value
    if len(checked) > MAX_PUBLIC_KEYS:
        raise ValueError(
            f"ExecutionContext public bag exceeds maximum of {MAX_PUBLIC_KEYS} keys "
            f"(got {len(checked)})"
        )
    encoded = json.dumps(checked, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_PUBLIC_BYTES:
        raise ValueError(
            f"ExecutionContext public bag exceeds maximum of {MAX_PUBLIC_BYTES} bytes "
            f"(got {len(encoded)})"
        )
    return MappingProxyType(checked)


def _validate_hidden(data: Mapping[str, Any]) -> Mapping[str, Any]:
    if not data:
        return _EMPTY_HIDDEN
    checked: dict[str, Any] = {}
    for key, value in data.items():
        _validate_key(key)
        checked[key] = value
    return MappingProxyType(checked)


class ExecutionContext:
    """Facade over the active execution's immutable :class:`ContextSnapshot`."""

    @property
    def tenant_id(self) -> str | None:
        return _authority_readers.tenant_id()

    @property
    def user_id(self) -> str | None:
        return _authority_readers.user_id()

    @property
    def all_tenants(self) -> bool:
        return _authority_readers.all_tenants()

    @property
    def correlation_id(self) -> str:
        return correlation_id.get("")

    @property
    def public(self) -> Mapping[str, Primitive]:
        return _current_context.get().public

    @property
    def hidden(self) -> Mapping[str, Any]:
        return _current_context.get().hidden

    def snapshot(self) -> ContextSnapshot:
        return _current_context.get()

    def get(self, key: str, default: Any = None, *, hidden: bool = False) -> Any:
        snap = _current_context.get()
        bag = snap.hidden if hidden else snap.public
        return bag.get(key, default)

    def get_hidden(self, key: str, default: Any = None) -> Any:
        return _current_context.get().hidden.get(key, default)

    def put(self, key: str, value: Any, *, hidden: bool = False) -> Token[ContextSnapshot]:
        """Store *key* -> *value* by replacing the snapshot immutably."""
        current = _current_context.get()
        if hidden:
            new_hidden = _validate_hidden({**current.hidden, key: value})
            return _current_context.set(ContextSnapshot(public=current.public, hidden=new_hidden))
        new_public = _validate_public({**current.public, key: value})
        return _current_context.set(ContextSnapshot(public=new_public, hidden=current.hidden))

    def put_hidden(self, key: str, value: Any) -> Token[ContextSnapshot]:
        """Store an in-memory-only value that is never serialized."""
        return self.put(key, value, hidden=True)

    def put_many(
        self,
        public: Mapping[str, Primitive] | None = None,
        *,
        hidden: Mapping[str, Any] | None = None,
    ) -> Token[ContextSnapshot]:
        """Atomically layer multiple public and/or hidden entries onto the current snapshot."""
        current = _current_context.get()
        new_public = (
            _validate_public({**current.public, **public}) if public is not None else current.public
        )
        new_hidden = (
            _validate_hidden({**current.hidden, **hidden}) if hidden is not None else current.hidden
        )
        return _current_context.set(ContextSnapshot(public=new_public, hidden=new_hidden))

    def reset(self, token: Token[ContextSnapshot]) -> None:
        _current_context.reset(token)


sm_context = ExecutionContext()


def enter_execution_context(
    *,
    public: Mapping[str, Primitive] | None = None,
    hidden: Mapping[str, Any] | None = None,
    inherit: bool = False,
) -> Token[ContextSnapshot]:
    """Enter an execution context and return the reset token (for signal pairs)."""
    base = _current_context.get() if inherit else _EMPTY_SNAPSHOT
    new_public = _validate_public({**base.public, **public}) if public is not None else base.public
    new_hidden = _validate_hidden({**base.hidden, **hidden}) if hidden is not None else base.hidden
    return _current_context.set(ContextSnapshot(public=new_public, hidden=new_hidden))


def exit_execution_context(token: Token[ContextSnapshot]) -> None:
    """Reset an execution context previously entered via :func:`enter_execution_context`."""
    _current_context.reset(token)


@contextmanager
def execution_context(
    *,
    public: Mapping[str, Primitive] | None = None,
    hidden: Mapping[str, Any] | None = None,
    inherit: bool = False,
) -> Generator[ExecutionContext]:
    """Scope an :class:`ExecutionContext` and reset it on exit.

    With ``inherit=False`` (the default — ASGI requests, worker tasks, outbox
    deliveries) starts a fresh empty snapshot so ambient state never leaks in.
    With ``inherit=True`` layers *public* / *hidden* onto the active snapshot.
    """
    token = enter_execution_context(public=public, hidden=hidden, inherit=inherit)
    try:
        yield sm_context
    finally:
        exit_execution_context(token)


def reset_execution_context() -> None:
    """Clear the active execution context (for test/process isolation)."""
    _current_context.set(_EMPTY_SNAPSHOT)


__all__ = [
    "MAX_PUBLIC_BYTES",
    "MAX_PUBLIC_KEYS",
    "OWNER_HEADER",
    "RESERVED_AUTHORITY_KEYS",
    "TENANT_HEADER",
    "ContextSnapshot",
    "ExecutionContext",
    "Primitive",
    "enter_execution_context",
    "execution_context",
    "exit_execution_context",
    "register_authority_readers",
    "reset_execution_context",
    "sm_context",
]
