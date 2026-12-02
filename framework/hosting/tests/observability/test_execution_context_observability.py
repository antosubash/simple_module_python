"""Observability & middleware integration tests for ExecutionContext and @request_once."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request
from simple_module_core.runtime.context import execution_context, sm_context
from simple_module_core.runtime.memo import in_request_memo_scope, request_memo_scope, request_once
from simple_module_hosting.observability import sentry as sm_sentry
from simple_module_hosting.observability.log_sinks import QueueSinkHandler
from simple_module_hosting.observability.logging import JsonFormatter
from simple_module_hosting.observability.sentry_scrub_text import REDACTED
from simple_module_hosting.pipeline.middleware import CorrelationIdMiddleware
from simple_module_test.app.process_state import reset_process_state
from starlette.responses import JSONResponse


def _record(msg: str = "hello") -> logging.LogRecord:
    rec = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )
    rec.correlation_id = "cid-1"
    return rec


class TestJsonFormatterContextScrubbing:
    def test_emits_scrubbed_public_and_never_hidden(self) -> None:
        formatter = JsonFormatter()
        with execution_context():
            sm_context.put("order_id", "ord-42")
            sm_context.put("api_key", "sk-live-secret")
            sm_context.put("note", "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig")
            # Reserved LogRecord / standard JSON fields must be ignored.
            sm_context.put("name", "spoofed-logger")
            sm_context.put("level", "CRITICAL")
            sm_context.put_hidden("raw_jwt", "never-log-me")

            parsed = json.loads(formatter.format(_record()))

        assert parsed["order_id"] == "ord-42"
        assert parsed["api_key"] == REDACTED
        assert "eyJhbGciOiJIUzI1NiJ9" not in parsed["note"]
        assert REDACTED in parsed["note"]
        assert parsed["logger"] == "app.test"
        assert parsed["level"] == "INFO"
        assert "name" not in parsed
        assert "raw_jwt" not in parsed
        assert "never-log-me" not in json.dumps(parsed)

    def test_queue_sink_handler_captures_public_redacted_and_never_hidden(self) -> None:
        captured: list[logging.LogRecord] = []

        class _Sink:
            def emit_batch(self, records: Any) -> None:
                captured.extend(records)

        handler = QueueSinkHandler(_Sink())
        with execution_context():
            sm_context.put("batch_id", "b-7")
            sm_context.put("password", "hunter2")
            sm_context.put_hidden("internal_secret", "do-not-retain")
            prepared = handler.prepare(_record())

        assert getattr(prepared, "batch_id", None) == "b-7"
        assert getattr(prepared, "password", None) == REDACTED
        assert not hasattr(prepared, "internal_secret")
        assert "do-not-retain" not in str(prepared.__dict__)


class TestSentryContextScrubbing:
    async def test_route_exception_attaches_scrubbed_public_and_never_hidden(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sentry_sdk = pytest.importorskip("sentry_sdk")
        from sentry_sdk.transport import Transport

        class _Capture(Transport):
            def __init__(self, options: dict[str, Any] | None = None) -> None:
                super().__init__(options)
                self.events: list[dict[str, Any]] = []

            def capture_envelope(self, envelope: Any) -> None:
                for item in envelope.items:
                    if item.type == "event":
                        self.events.append(item.payload.json)

        monkeypatch.setenv("SM_SENTRY_DSN", "https://key@o0.ingest.sentry.io/1")
        fake = _Capture()
        assert sm_sentry.init_sentry(sm_sentry.PROCESS_WEB, transport=fake)
        try:
            app = FastAPI()
            app.add_middleware(CorrelationIdMiddleware)
            app.add_middleware(sm_sentry.SentryContextMiddleware)

            hidden_val = "".join(["HIDDEN", "-SECRET-", "98765"])

            @app.get("/boom")
            async def boom(request: Request) -> None:
                sm_context.put("campaign_id", "camp-9")
                sm_context.put("secret_token", "tok-999")
                sm_context.put("header_copy", "Bearer super-secret-token")
                sm_context.put_hidden("private_key", hidden_val)
                raise RuntimeError("boom")

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://test",
            ) as client:
                await client.get("/boom")

            sentry_sdk.flush()
            assert len(fake.events) == 1
            event = fake.events[0]
            exec_ctx = event["contexts"]["execution"]
            assert exec_ctx["campaign_id"] == "camp-9"
            assert exec_ctx["secret_token"] == REDACTED
            assert "super-secret-token" not in exec_ctx["header_copy"]
            assert "private_key" not in exec_ctx
            assert hidden_val not in str(event)
            # Context must be cleaned up after request exit.
            assert dict(sm_context.public) == {}
            assert dict(sm_context.hidden) == {}
            assert not in_request_memo_scope()

            # A subsequent unrelated capture after a normal request must not inherit metadata.
            @app.get("/ok")
            async def ok() -> JSONResponse:
                sm_context.put("campaign_id", "camp-after")
                return JSONResponse({"ok": True})

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                resp = await client.get("/ok")
                assert resp.status_code == 200

            sentry_sdk.capture_message("after-request-event")
            sentry_sdk.flush()
            assert len(fake.events) == 2
            assert "execution" not in fake.events[1].get("contexts", {})
        finally:
            sm_sentry.reset_sentry()

    def test_credential_shaped_public_key_is_dropped_from_logs_and_sinks(self) -> None:
        jwt_key = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig1234567890"
        formatter = JsonFormatter()
        sink_records: list[logging.LogRecord] = []

        class _CaptureSink:
            def emit_batch(self, records: list[logging.LogRecord]) -> None:
                sink_records.extend(records)

        handler = QueueSinkHandler(_CaptureSink())  # type: ignore[arg-type]
        with execution_context():
            sm_context.put(jwt_key, "val")
            sm_context.put("safe_key", "ok")
            rec = logging.LogRecord("demo", logging.INFO, __file__, 1, "hi", (), None)
            parsed = json.loads(formatter.format(rec))
            prepared = handler.prepare(rec)

        assert jwt_key not in parsed
        assert parsed["safe_key"] == "ok"
        assert jwt_key not in prepared.__dict__
        assert prepared.__dict__["safe_key"] == "ok"

    async def test_sentry_excludes_cancelled_request_and_prefers_exception_snapshot(self) -> None:
        import asyncio

        app = FastAPI()
        app.add_middleware(CorrelationIdMiddleware)
        app.add_middleware(sm_sentry.SentryContextMiddleware)

        @app.get("/cancel")
        async def cancel_route() -> None:
            sm_context.put("cancelled_tag", "nope")
            raise asyncio.CancelledError

        @app.get("/err")
        async def err_route() -> None:
            sm_context.put("req_tag", "from-request")
            raise ValueError("boom")

        before_send = sm_sentry.build_before_send(sm_sentry.PROCESS_WEB)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=True),
            base_url="http://test",
        ) as client:
            with pytest.raises(asyncio.CancelledError):
                await client.get("/cancel")

            ev_after_cancel = before_send({"message": "unrelated"}, {})
            assert ev_after_cancel is not None
            assert "execution" not in ev_after_cancel.get("contexts", {})

            with execution_context(public={"ambient": "outer"}):
                try:
                    await client.get("/err")
                except ValueError as exc:
                    ev_err = before_send({}, {"exc_info": (ValueError, exc, exc.__traceback__)})
                assert ev_err is not None
                assert ev_err["contexts"]["execution"] == {"req_tag": "from-request"}


class TestAsgiMiddlewareScoping:
    async def test_scopes_execution_context_and_request_once_per_request(self) -> None:
        calls = 0

        @request_once
        async def compute() -> int:
            nonlocal calls
            calls += 1
            return calls

        app = FastAPI()
        app.add_middleware(CorrelationIdMiddleware)

        @app.get("/check")
        async def check() -> JSONResponse:
            sm_context.put("route_tag", "ok")
            sm_context.put_hidden("local_only", "secret")
            v1 = await compute()
            v2 = await compute()
            return JSONResponse({"v1": v1, "v2": v2, "public": dict(sm_context.public)})

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            r1 = await client.get("/check")
            r2 = await client.get("/check")

        assert r1.json() == {"v1": 1, "v2": 1, "public": {"route_tag": "ok"}}
        assert r2.json() == {"v1": 2, "v2": 2, "public": {"route_tag": "ok"}}
        assert dict(sm_context.public) == {}
        assert dict(sm_context.hidden) == {}
        assert not in_request_memo_scope()

    def test_reset_process_state_clears_context_and_memo(self) -> None:
        sm_context.put("leaked", "yes")
        sm_context.put_hidden("leaked_hidden", "yes")
        with request_memo_scope():
            reset_process_state()
            assert dict(sm_context.public) == {}
            assert dict(sm_context.hidden) == {}
            assert not in_request_memo_scope()
