"""Edge-case regression tests for @request_once memoization."""

from __future__ import annotations

import asyncio
import contextlib

from simple_module_core.runtime.memo import request_memo_scope, request_once


class TestRequestOnceEdgeCases:
    async def test_keyword_argument_order_is_preserved_in_default_key(self) -> None:
        @request_once
        async def fields(**kwargs: int) -> tuple[str, ...]:
            return tuple(kwargs)

        with request_memo_scope():
            first = await fields(a=1, b=2)
            second = await fields(b=2, a=1)
            assert first == ("a", "b")
            assert second == ("b", "a")

    async def test_child_of_failed_producer_joins_subsequent_retry(self) -> None:
        calls = 0
        release_child = asyncio.Event()
        retry_started = asyncio.Event()
        finish_retry = asyncio.Event()
        child_task: asyncio.Task[str] | None = None

        @request_once
        async def fetch(key: str) -> str:
            nonlocal calls, child_task
            calls += 1
            if calls == 1:

                async def delayed_child() -> str:
                    await release_child.wait()
                    return await fetch(key)

                child_task = asyncio.create_task(delayed_child())
                raise RuntimeError("transient")
            retry_started.set()
            await finish_retry.wait()
            return f"ok-{calls}"

        with request_memo_scope():
            with contextlib.suppress(RuntimeError):
                await fetch("k")
            assert child_task is not None
            retry_task = asyncio.create_task(fetch("k"))
            await retry_started.wait()
            release_child.set()
            await asyncio.sleep(0)
            finish_retry.set()
            r_retry, r_child = await asyncio.gather(retry_task, child_task)

        assert r_retry == "ok-2"
        assert r_child == "ok-2"
        assert calls == 2
