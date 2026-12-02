"""Per-request async memoization backed by a ``ContextVar`` scope.

``@request_once`` caches the result of an ``async`` function for the duration
of an active :func:`request_memo_scope` (entered by the hosting ASGI
middleware). Every cache entry is keyed on
``(tenant_id, all_tenants, user_id, fn, args_key)`` so switching tenants,
entering ``all_tenants()``, or changing the active ``user_id`` (for example to
anonymous or another user) mid-request never returns stale values. Role or
permission changes that keep the same ``user_id`` still hit the cached entry.

Outside an active request scope (unit tests, Celery workers, CLI commands),
``@request_once`` is a strict no-op so state never bleeds across executions.

.. warning::

   Never cache ``AsyncSession`` objects or mutable ORM instances with
   ``@request_once``. Sessions are bound to transaction lifecycles and ORM
   instances can be mutated or expired across callers; return immutable DTOs,
   primitives, or frozen dataclasses instead.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
from collections.abc import Awaitable, Callable, Generator, Hashable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, overload

from simple_module_core.runtime.context import sm_context


@dataclass
class _MemoScope:
    entries: dict[Any, Any] = field(default_factory=dict)
    loop: asyncio.AbstractEventLoop | None = None
    closed: bool = False


_request_memo_scope: ContextVar[_MemoScope | None] = ContextVar(
    "sm_request_memo_scope", default=None
)
_in_flight_keys: ContextVar[frozenset[Any]] = ContextVar(
    "sm_request_memo_in_flight", default=frozenset()
)


@dataclass(frozen=True)
class _CachedValue:
    value: Any


@dataclass
class _InFlight:
    future: asyncio.Future[Any]
    waiters: int = 0


def in_request_memo_scope() -> bool:
    """Return ``True`` when inside an active, open :func:`request_memo_scope`."""
    scope = _request_memo_scope.get()
    return scope is not None and not scope.closed


@contextmanager
def request_memo_scope() -> Generator[None]:
    """Activate a fresh per-request memoization store and close it on exit."""
    scope = _MemoScope()
    token = _request_memo_scope.set(scope)
    try:
        yield
    finally:
        scope.closed = True
        scope.entries.clear()
        _request_memo_scope.reset(token)


@contextmanager
def suspend_request_memo_scope() -> Generator[None]:
    """Temporarily disable request memoization (e.g. for in-process outbox/task boundaries)."""
    token = _request_memo_scope.set(None)
    try:
        yield
    finally:
        _request_memo_scope.reset(token)


def reset_request_memo() -> None:
    """Discard any active request memoization scope (for test/process isolation)."""
    scope = _request_memo_scope.get()
    if scope is not None:
        scope.closed = True
        scope.entries.clear()
    _request_memo_scope.set(None)
    _in_flight_keys.set(frozenset())


def _default_args_key(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Hashable:
    return (args, tuple(sorted(kwargs.items())))


def _make_cache_key(
    fn: Callable[..., Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    key_fn: Callable[..., Hashable] | None,
) -> Hashable:
    args_key = key_fn(*args, **kwargs) if key_fn is not None else _default_args_key(args, kwargs)
    cache_key = (
        sm_context.tenant_id,
        sm_context.all_tenants,
        sm_context.user_id,
        fn,
        args_key,
    )
    hash(cache_key)
    return cache_key


@overload
def request_once[**P, R](
    fn: Callable[P, Awaitable[R]],
    *,
    key: None = None,
) -> Callable[P, Awaitable[R]]: ...


@overload
def request_once[**P, R](
    fn: None = None,
    *,
    key: Callable[P, Hashable] | None = None,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]: ...


def request_once[**P, R](
    fn: Callable[P, Awaitable[R]] | None = None,
    *,
    key: Callable[P, Hashable] | None = None,
) -> Callable[P, Awaitable[R]] | Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Memoize an ``async`` function per request, keyed by authority + arguments.

    Deduplicates concurrent in-flight calls (e.g. via ``asyncio.gather``) for
    the same key within a single request. Exceptions are not cached.

    Do **not** decorate functions returning ``AsyncSession`` or mutable ORM
    instances.
    """

    def decorate(target: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        if not inspect.iscoroutinefunction(target):
            raise TypeError(f"@request_once can only decorate async functions, got {target!r}")

        @functools.wraps(target)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            scope = _request_memo_scope.get()
            if scope is None or scope.closed:
                return await target(*args, **kwargs)

            loop = asyncio.get_running_loop()
            if scope.loop is None:
                scope.loop = loop
            elif scope.loop is not loop:
                return await target(*args, **kwargs)

            cache_key = _make_cache_key(target, args, kwargs, key)
            store = scope.entries
            entry = store.get(cache_key)
            if isinstance(entry, _CachedValue):
                return entry.value
            if isinstance(entry, _InFlight):
                if cache_key in _in_flight_keys.get():
                    return await target(*args, **kwargs)
                entry.waiters += 1
                try:
                    return await asyncio.shield(entry.future)
                finally:
                    entry.waiters -= 1

            flight = _InFlight(future=loop.create_future())
            store[cache_key] = flight
            active_keys = _in_flight_keys.get()
            in_flight_token = _in_flight_keys.set(active_keys | {cache_key})
            try:
                result = await target(*args, **kwargs)
            except BaseException as exc:
                if store.get(cache_key) is flight:
                    store.pop(cache_key, None)
                if not flight.future.done():
                    if isinstance(exc, asyncio.CancelledError):
                        flight.future.cancel()
                    elif flight.waiters > 0:
                        flight.future.set_exception(exc)
                raise
            else:
                if not scope.closed and store.get(cache_key) is flight:
                    store[cache_key] = _CachedValue(result)
                if not flight.future.done():
                    flight.future.set_result(result)
                return result
            finally:
                _in_flight_keys.reset(in_flight_token)

        return wrapper

    if fn is not None:
        return decorate(fn)
    return decorate


__all__ = [
    "in_request_memo_scope",
    "request_memo_scope",
    "request_once",
    "reset_request_memo",
    "suspend_request_memo_scope",
]
