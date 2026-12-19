"""Shared per-loop and post-fork safe asyncio Redis client pool."""

from __future__ import annotations

import asyncio
import os
import threading
import weakref
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from simple_module_hosting.locking._lease_redis_close import close_redis_client

_CROSS_LOOP_POLL_SECONDS = 0.02


@dataclass(eq=False)
class _ClientRecord:
    pid: int
    loop_ref: weakref.ReferenceType[asyncio.AbstractEventLoop]
    client: Any
    closing: bool = False
    closed: bool = False
    future: Future[None] | None = None
    host_ref: weakref.ReferenceType[asyncio.AbstractEventLoop] | None = None
    task: asyncio.Task[None] | None = None
    close_pid: int | None = None


_POOLS: set[weakref.ref[RedisClientPool]] = set()


def _reset_forked_pools() -> None:
    pid = os.getpid()
    for ref in tuple(_POOLS):
        pool = ref()
        if pool is None:
            continue
        pool._lock = threading.Lock()
        pool._records = [r for r in pool._records if not r.closed]
        for record in pool._records:
            pool._discard_forked_close_locked(record, pid)


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_forked_pools)


class RedisClientPool:
    """Rebuilds asyncio Redis clients per event loop and process and closes safely."""

    def __init__(
        self,
        url: str,
        *,
        factory: Any = None,
        socket_timeout: float = 1.0,
        retry_attempts: int = 0,
    ) -> None:
        self._url = url
        self._factory = factory
        self._socket_timeout = socket_timeout
        self._retry_attempts = retry_attempts
        self._lock = threading.Lock()
        self._records: list[_ClientRecord] = []
        _POOLS.add(weakref.ref(self, _POOLS.discard))

    def _new_client(self) -> Any:
        if self._factory is not None:
            return self._factory()
        import redis.asyncio as aioredis
        from redis.asyncio.retry import Retry
        from redis.backoff import NoBackoff

        return aioredis.from_url(
            self._url,
            socket_timeout=self._socket_timeout,
            socket_connect_timeout=self._socket_timeout,
            retry=Retry(NoBackoff(), self._retry_attempts),
        )

    @staticmethod
    def _resolve_cf(cf: Future[None], exc: BaseException | None = None) -> None:
        if not cf.done():
            cf.set_exception(exc) if exc is not None else cf.set_result(None)

    @staticmethod
    def _discard_forked_close_locked(record: _ClientRecord, pid: int | None = None) -> None:
        current_pid = os.getpid() if pid is None else pid
        if record.close_pid is not None and record.close_pid != current_pid:
            record.closing = False
            record.future = record.host_ref = record.task = record.close_pid = None

    @staticmethod
    def _clear_pending_locked(record: _ClientRecord, cf: Future[None]) -> None:
        if not record.closed and record.future is cf:
            record.closing = False
            record.future = record.host_ref = record.task = record.close_pid = None

    def _start_close(self, record: _ClientRecord, host: asyncio.AbstractEventLoop) -> None:
        """Schedule with the lock held, before any other caller can claim the record."""
        self._discard_forked_close_locked(record)
        if record.closed or (record.future is not None and not record.future.done()):
            return
        cf: Future[None] = Future()
        record.closing = True
        record.future = cf
        record.host_ref = weakref.ref(host)
        record.task = None
        record.close_pid = os.getpid()

        def on_task_done(done: asyncio.Task[None]) -> None:
            exc = None if done.cancelled() else done.exception()
            with self._lock:
                # Clear pre-step cancellations that bypassed _close_record's try block.
                self._clear_pending_locked(record, cf)
                self._resolve_cf(cf, exc)

        def spawn() -> None:
            with self._lock:
                if not cf.set_running_or_notify_cancel():
                    return
                if record.closed or record.future is not cf:
                    self._resolve_cf(cf)
                    return
            try:
                # Never create tasks under self._lock: eager task factories run inline.
                task = host.create_task(self._close_record(record, cf))
            except BaseException as exc:
                with self._lock:
                    self._clear_pending_locked(record, cf)
                    self._resolve_cf(cf, exc)
                return
            with self._lock:
                if record.future is cf and not record.closed:
                    record.task = task
            task.add_done_callback(on_task_done)

        try:
            # Allocate the coroutine only after the host actually accepts the handoff.
            host.call_soon_threadsafe(spawn)
        except RuntimeError:
            self._clear_pending_locked(record, cf)
            raise

    async def _close_record(self, record: _ClientRecord, cf: Future[None]) -> None:
        with self._lock:
            if record.closed or record.future is not cf:
                return
            owner = record.loop_ref()
            forked = record.pid != os.getpid()
            foreign_owner = forked or owner is not asyncio.get_running_loop()
        try:
            await close_redis_client(
                record.client, owner_loop=owner, foreign_owner=foreign_owner, forked=forked
            )
        except BaseException as exc:
            with self._lock:
                self._clear_pending_locked(record, cf)
                self._resolve_cf(cf, None if isinstance(exc, asyncio.CancelledError) else exc)
        else:
            with self._lock:
                record.closed = True
                if record in self._records:
                    self._records.remove(record)
                record.future = record.host_ref = record.task = record.close_pid = None
                self._resolve_cf(cf)

    def acquire_client(self) -> Any:
        current, pid = asyncio.get_running_loop(), os.getpid()
        with self._lock:
            active = None
            for record in self._records:
                owner = record.loop_ref()
                if record.pid != pid or owner is None or owner.is_closed():
                    self._start_close(record, current)
                elif owner is current and not record.closing and not record.closed:
                    active = record.client
            if active is not None:
                return active
            client = self._new_client()
            self._records.append(_ClientRecord(pid, weakref.ref(current), client))
            return client

    async def _await_shared_close(self, record: _ClientRecord) -> bool:
        with self._lock:
            self._discard_forked_close_locked(record)
            cf, host_ref = record.future, record.host_ref
            if cf is None:
                return record.closed
        wrapped = asyncio.wrap_future(cf)
        wrapped.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        while not wrapped.done():
            await asyncio.wait({wrapped}, timeout=_CROSS_LOOP_POLL_SECONDS)
            if cf.done():
                break
            host = host_ref() if host_ref else None
            if host is not None and not host.is_closed():
                if host.is_running():
                    continue
                if not cf.cancel():
                    if cf.done():
                        break
                    with self._lock:
                        task = record.task if record.future is cf else None
                    try:
                        if task is not None:
                            host.call_soon_threadsafe(task.cancel)
                        continue
                    except RuntimeError:
                        pass
            cf.cancel()
            with self._lock:
                self._clear_pending_locked(record, cf)
            break
        if cf.done() and not cf.cancelled():
            error = cf.exception()
            if error is not None:
                raise error
        with self._lock:
            return record.closed

    async def aclose(self) -> None:
        current, pid = asyncio.get_running_loop(), os.getpid()
        with self._lock:
            records = [record for record in self._records if not record.closed]
            for record in records:
                owner = record.loop_ref()
                live = record.pid == pid and owner is not None and not owner.is_closed()
                host = owner if live and owner.is_running() else current
                try:
                    self._start_close(record, host)
                except RuntimeError:
                    self._start_close(record, current)
        for record in records:
            while not await self._await_shared_close(record):
                with self._lock:
                    self._start_close(record, current)


__all__ = ["RedisClientPool", "_ClientRecord"]
