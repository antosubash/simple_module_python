"""Per-request async memoization backed by a ``ContextVar`` scope.

``@request_once`` caches the result of an ``async`` function for the duration
of an active :func:`request_memo_scope` (entered by the hosting ASGI
middleware). Every cache entry is keyed on
``(tenant_id, all_tenants, user_id, fn, args_key)`` so switching tenants,
entering ``all_tenants()``, or demoting a user mid-request never returns stale
values.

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
from dataclasses import dataclass
from typing import Any, overload

from simple_module_core.runtime.context import sm_context

_request_memo_scope: ContextVar[dict[Any, Any] | None] = ContextVar(
    "sm_request_memo_scope", default=None
)


@dataclass(frozen=True)
class _CachedValue:
    value: Any


@dataclass
class _InFlight:
    future: asyncio.Future[Any]
    waiters: int = 0


def in_request_memo_scope() -> bool:
    """Return ``True`` when inside an active :func:`request_memo_scope`."""
    return _request_memo_scope.get() is not None


@contextmanager
def request_memo_scope() -> Generator[None]:
    """Activate a fresh per-request memoization store and discard it on exit."""
    store: dict[Any, Any] = {}
    token = _request_memo_scope.set(store)
    try:
        yield
    finally:
        store.clear()
        _request_memo_scope.reset(token)


def reset_request_memo() -> None:
    """Discard any active request memoization scope (for test/process isolation)."""
    _request_memo_scope.set(None)


def _default_args_key(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Hashable:
    if not kwargs:
        return args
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
            store = _request_memo_scope.get()
            if store is None:
                return await target(*args, **kwargs)

            cache_key = _make_cache_key(target, args, kwargs, key)
            entry = store.get(cache_key)
            if isinstance(entry, _CachedValue):
                return entry.value
            if isinstance(entry, _InFlight):
                entry.waiters += 1
                try:
                    return await asyncio.shield(entry.future)
                finally:
                    entry.waiters -= 1

            loop = asyncio.get_running_loop()
            flight = _InFlight(future=loop.create_future())
            store[cache_key] = flight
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
                if store.get(cache_key) is flight:
                    store[cache_key] = _CachedValue(result)
                if not flight.future.done():
                    flight.future.set_result(result)
                return result

        return wrapper

    if fn is not None:
        return decorate(fn)
    return decorate


__all__ = [
    "in_request_memo_scope",
    "request_memo_scope",
    "request_once",
    "reset_request_memo",
]
