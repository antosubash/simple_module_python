"""Tests for @request_once per-request async memoization."""

from __future__ import annotations

import asyncio

import pytest
from simple_module_core.runtime.memo import (
    in_request_memo_scope,
    request_memo_scope,
    request_once,
    reset_request_memo,
)
from simple_module_db.models.listeners import current_user_id
from simple_module_db.scoping.tenancy import all_tenants, tenant_context


class TestRequestOnceBasics:
    def test_rejects_sync_function(self) -> None:
        with pytest.raises(TypeError, match="async"):

            @request_once  # type: ignore[arg-type]
            def sync_fn() -> int:
                return 1

    async def test_noop_outside_request_scope(self) -> None:
        calls = 0

        @request_once
        async def fetch(x: int) -> int:
            nonlocal calls
            calls += 1
            return x * 2

        assert not in_request_memo_scope()
        assert await fetch(3) == 6
        assert await fetch(3) == 6
        assert calls == 2

    async def test_caches_within_scope_including_none(self) -> None:
        calls = 0

        @request_once
        async def maybe(flag: bool) -> str | None:
            nonlocal calls
            calls += 1
            return "hit" if flag else None

        with request_memo_scope():
            assert in_request_memo_scope()
            assert await maybe(False) is None
            assert await maybe(False) is None
            assert await maybe(True) == "hit"
            assert await maybe(True) == "hit"
            assert calls == 2

        assert not in_request_memo_scope()
        with request_memo_scope():
            assert await maybe(True) == "hit"
            assert calls == 3

    async def test_custom_key_extractor(self) -> None:
        calls = 0

        @request_once(key=lambda payload: payload["id"])
        async def load(payload: dict[str, int]) -> int:
            nonlocal calls
            calls += 1
            return payload["id"] + 10

        with request_memo_scope():
            assert await load({"id": 5}) == 15
            assert await load({"id": 5}) == 15
            assert calls == 1

    async def test_cleans_up_on_exception(self) -> None:
        calls = 0

        @request_once
        async def work() -> int:
            nonlocal calls
            calls += 1
            return calls

        with pytest.raises(RuntimeError, match="boom"), request_memo_scope():
            assert await work() == 1
            raise RuntimeError("boom")

        assert not in_request_memo_scope()
        with request_memo_scope():
            assert await work() == 2


class TestRequestOnceConcurrency:
    async def test_deduplicates_concurrent_gather_calls(self) -> None:
        calls = 0
        started = asyncio.Event()
        release = asyncio.Event()

        @request_once
        async def slow(key: str) -> str:
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return f"value:{key}:{calls}"

        with request_memo_scope():
            task1 = asyncio.create_task(slow("a"))
            await started.wait()
            task2 = asyncio.create_task(slow("a"))
            task3 = asyncio.create_task(slow("a"))
            await asyncio.sleep(0)
            release.set()
            results = await asyncio.gather(task1, task2, task3)

        assert results == ["value:a:1", "value:a:1", "value:a:1"]
        assert calls == 1

    async def test_exceptions_are_not_cached_and_propagate_to_waiters(self) -> None:
        calls = 0
        gate = asyncio.Event()

        @request_once
        async def flaky() -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                await gate.wait()
                raise ValueError("transient")
            return "recovered"

        with request_memo_scope():
            t1 = asyncio.create_task(flaky())
            t2 = asyncio.create_task(flaky())
            await asyncio.sleep(0)
            gate.set()
            res = await asyncio.gather(t1, t2, return_exceptions=True)
            assert all(isinstance(r, ValueError) for r in res)
            assert await flaky() == "recovered"
            assert await flaky() == "recovered"
            assert calls == 2


class TestRequestOnceAuthorityIsolation:
    async def test_tenant_switch_and_all_tenants_do_not_return_stale_cache(self) -> None:
        calls = 0

        @request_once
        async def current_label() -> str:
            nonlocal calls
            calls += 1
            return f"call-{calls}"

        with request_memo_scope(), tenant_context("acme"):
            a1 = await current_label()
            a2 = await current_label()
            assert a1 == a2 == "call-1"

            with tenant_context("beta"):
                b1 = await current_label()
                assert b1 == "call-2"

            with all_tenants():
                p1 = await current_label()
                p2 = await current_label()
                assert p1 == p2 == "call-3"

            assert await current_label() == "call-1"
        assert calls == 3

    async def test_user_demotion_invalidates_cache_key(self) -> None:
        calls = 0

        @request_once
        async def whoami() -> str | None:
            nonlocal calls
            calls += 1
            return f"{current_user_id.get()}:{calls}"

        with request_memo_scope():
            token = current_user_id.set("user-1")
            try:
                assert await whoami() == "user-1:1"
                assert await whoami() == "user-1:1"
                # Simulate mid-request principal demotion (e.g. revoked account).
                demote_token = current_user_id.set(None)
                try:
                    assert await whoami() == "None:2"
                    assert await whoami() == "None:2"
                finally:
                    current_user_id.reset(demote_token)
            finally:
                current_user_id.reset(token)
        assert calls == 2

    def test_reset_request_memo_clears_scope(self) -> None:
        with request_memo_scope():
            assert in_request_memo_scope()
            reset_request_memo()
            assert not in_request_memo_scope()

    async def test_positional_and_keyword_args_do_not_collide(self) -> None:
        @request_once
        async def echo(
            *args: object, **kwargs: object
        ) -> tuple[tuple[object, ...], dict[str, object]]:
            return args, kwargs

        with request_memo_scope():
            r_kw = await echo(x=1)
            r_pos = await echo((), (("x", 1),))
            assert r_kw == ((), {"x": 1})
            assert r_pos == (((), (("x", 1),)), {})

    async def test_closed_scope_is_inactive_in_detached_child_task(self) -> None:
        calls = 0
        release = asyncio.Event()

        @request_once
        async def compute() -> int:
            nonlocal calls
            calls += 1
            return calls

        async def child() -> tuple[int, int]:
            await release.wait()
            return await compute(), await compute()

        with request_memo_scope():
            assert await compute() == 1
            task = asyncio.create_task(child())
            await asyncio.sleep(0)

        release.set()
        c1, c2 = await task
        assert (c1, c2) == (2, 3)

    async def test_inherited_scope_bypasses_on_different_event_loop(self) -> None:
        import contextvars
        import threading

        calls = 0
        started = asyncio.Event()
        finish = asyncio.Event()

        @request_once
        async def slow(k: str) -> tuple[str, int]:
            nonlocal calls
            calls += 1
            n = calls
            if n == 1:
                started.set()
                await finish.wait()
            return k, n

        results: list[tuple[str, int]] = []
        errors: list[BaseException] = []

        with request_memo_scope():
            t1 = asyncio.create_task(slow("a"))
            await started.wait()
            ctx_copy = contextvars.copy_context()

            def run_other_loop() -> None:
                try:
                    results.append(ctx_copy.run(asyncio.run, slow("a")))
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            thread = threading.Thread(target=run_other_loop)
            thread.start()
            thread.join(timeout=5)
            finish.set()
            r1 = await t1

        assert errors == []
        assert r1 == ("a", 1)
        assert results == [("a", 2)]

    async def test_same_key_reentry_does_not_deadlock(self) -> None:
        calls = 0

        @request_once
        async def reenter(depth: int) -> int:
            nonlocal calls
            calls += 1
            if depth == 0 and calls == 1:
                return 10 + await reenter(0)
            return 1

        with request_memo_scope():
            assert await asyncio.wait_for(reenter(0), timeout=2.0) == 11
        assert calls == 2
