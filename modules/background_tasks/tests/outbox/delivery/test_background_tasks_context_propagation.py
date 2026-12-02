"""End-to-end context propagation tests: HTTP -> Outbox -> Celery worker."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx
from background_tasks.executions.context_propagation import (
    CORRELATION_ID_HEADER,
    OUTBOX_CONTEXT_KEY,
    PUBLIC_CONTEXT_HEADER,
    stamp_context,
)
from background_tasks.executions.tenant_context import (
    OWNER_HEADER,
    TENANT_HEADER,
    message_owner,
    message_tenant,
)
from background_tasks.models import OutboxMessage
from background_tasks.outbox.claim import OutboxPolicy
from background_tasks.outbox.dispatch import dispatch
from background_tasks.outbox.transport import OutboxTransport
from background_tasks.worker.log_context import get_log_context
from background_tasks.worker.signals import on_task_postrun, on_task_prerun
from background_tasks.worker.tenant_celery import TenantCelery
from fastapi import FastAPI
from simple_module_core.eventing.durable_events import DurableContext
from simple_module_core.eventing.events import Event, EventBus
from simple_module_core.runtime.context import execution_context, sm_context
from simple_module_core.runtime.correlation import correlation_id
from simple_module_db import current_tenant_id, tenant_context
from simple_module_hosting.pipeline.middleware import CorrelationIdMiddleware
from simple_module_test.db._schema import _create_all_tables
from sqlalchemy import select
from starlette.responses import JSONResponse


@dataclass
class OrderQueued(Event):
    order_id: str


class TestEndToEndHttpToOutboxToWorker:
    async def test_propagates_correlation_and_public_never_hidden_or_secrets(
        self, db_state: Any
    ) -> None:
        # Prepare the schema via the plugin helper so Postgres truncates rows
        # left in background_tasks_outbox by earlier tests in the same worker (#1360).
        await _create_all_tables(db_state.engine)
        bus = EventBus()
        seen_in_handler: dict[str, Any] = {}
        seen_in_worker: dict[str, Any] = {}

        celery = TenantCelery("ctx-e2e")
        celery.conf.update(task_always_eager=False)
        captured_headers: dict[str, Any] = {}

        @celery.task(name="orders.process")
        def process_order(order_id: str) -> str:
            return order_id

        # Intercept broker send_task so TenantPublishMixin.apply_async runs for real.
        def fake_send_task(name: str, args=None, kwargs=None, **options):
            headers = dict(options.get("headers") or {})
            captured_headers.update(headers)
            return SimpleNamespace(id="celery-task-1", headers=headers)

        celery.send_task = fake_send_task  # type: ignore[method-assign]

        async def handle_order(event: OrderQueued, ctx: DurableContext) -> None:
            seen_in_handler["order_id"] = event.order_id
            seen_in_handler["correlation_id"] = sm_context.correlation_id
            seen_in_handler["public"] = dict(sm_context.public)
            seen_in_handler["hidden"] = dict(sm_context.hidden)
            seen_in_handler["tenant_id"] = current_tenant_id.get()
            process_order.apply_async(args=[event.order_id])

        bus.subscribe_durable(OrderQueued, handle_order, name="orders.handle")
        services = SimpleNamespace(
            settings=SimpleNamespace(
                outbox_max_attempts=3,
                outbox_lease_seconds=60,
                outbox_handler_timeout_seconds=None,
                task_always_eager=False,
            ),
            celery=None,
        )
        transport = OutboxTransport(services=services, bus=bus, db_state=db_state)  # type: ignore[arg-type]
        bus.durable_transport = transport

        app = FastAPI()
        app.add_middleware(CorrelationIdMiddleware)

        @app.post("/orders")
        async def create_order() -> JSONResponse:
            sm_context.put("feature", "checkout")
            sm_context.put("api_key", "sk-never-propagate")
            sm_context.put("trace_note", "Bearer tok-secret-123")
            sm_context.put_hidden("raw_secret", "never-cross-boundary")
            with tenant_context("acme"):
                async with db_state.session_factory() as session:
                    await bus.publish_durable(OrderQueued(order_id="ord-1"), session)
                    await session.commit()
            return JSONResponse({"ok": True})

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post("/orders", headers={"X-Correlation-ID": "cid-http-99"})
            assert resp.status_code == 200

        # Inspect persisted OutboxMessage row: hidden & sensitive keys must be absent.
        async with db_state.session_factory() as session:
            rows = list((await session.execute(select(OutboxMessage))).scalars().all())
        assert len(rows) == 1
        row_payload = rows[0].payload
        assert row_payload["order_id"] == "ord-1"
        meta = row_payload[OUTBOX_CONTEXT_KEY]
        assert meta["correlation_id"] == "cid-http-99"
        assert meta["public"]["feature"] == "checkout"
        assert "api_key" not in meta["public"]
        assert "raw_secret" not in str(row_payload)
        assert "never-cross-boundary" not in str(row_payload)
        assert "tok-secret-123" not in str(row_payload)

        # Deliver the outbox row outside the HTTP request.
        assert correlation_id.get("") == ""
        assert dict(sm_context.public) == {}
        policy = OutboxPolicy(max_attempts=3, lease_seconds=60)
        result = await dispatch(db_state.session_factory, bus, policy)
        assert result.delivered == 1

        assert seen_in_handler["order_id"] == "ord-1"
        assert seen_in_handler["correlation_id"] == "cid-http-99"
        assert seen_in_handler["public"]["feature"] == "checkout"
        assert "api_key" not in seen_in_handler["public"]
        assert seen_in_handler["hidden"] == {}
        assert seen_in_handler["tenant_id"] == "acme"

        # Verify Celery headers stamped by the handler, then simulate worker prerun/postrun.
        import json

        assert captured_headers[CORRELATION_ID_HEADER] == "cid-http-99"
        assert json.loads(captured_headers[PUBLIC_CONTEXT_HEADER])["feature"] == "checkout"
        assert "raw_secret" not in str(captured_headers)

        fake_worker_task = SimpleNamespace(
            name="orders.process",
            request=SimpleNamespace(
                is_eager=False,
                headers={**captured_headers, TENANT_HEADER: "acme"},
            ),
        )
        on_task_prerun(
            sender=fake_worker_task,
            task_id="celery-task-1",
            task=fake_worker_task,
            args=["ord-1"],
            kwargs={},
        )
        try:
            seen_in_worker["correlation_id"] = sm_context.correlation_id
            seen_in_worker["public"] = get_log_context()
            seen_in_worker["tenant_id"] = sm_context.tenant_id
        finally:
            on_task_postrun(sender=fake_worker_task, task_id="celery-task-1", task=fake_worker_task)

        assert seen_in_worker["correlation_id"] == "cid-http-99"
        assert seen_in_worker["public"]["feature"] == "checkout"
        assert seen_in_worker["public"]["task_id"] == "celery-task-1"
        assert seen_in_worker["public"]["task_name"] == "orders.process"
        assert seen_in_worker["tenant_id"] == "acme"
        # Postrun must clean up completely.
        assert sm_context.correlation_id == ""
        assert get_log_context() == {}


class TestAuthorityHeadersNeverOverridden:
    def test_incoming_sm_context_cannot_spoof_tenant_or_owner(self) -> None:
        fake_task = SimpleNamespace(
            name="demo.spoof",
            request=SimpleNamespace(
                is_eager=False,
                headers={
                    TENANT_HEADER: "acme",
                    OWNER_HEADER: "owner-1",
                    CORRELATION_ID_HEADER: "cid-safe",
                    PUBLIC_CONTEXT_HEADER: {
                        "tenant_id": "evil-tenant",
                        "sm_tenant_id": "evil-tenant",
                        "sm_owner_id": "evil-owner",
                        "user_id": "evil-user",
                        "all_tenants": True,
                        "api_key": "leaked-key",
                        "job_tag": "legit",
                    },
                },
            ),
        )
        on_task_prerun(sender=fake_task, task_id="t-spoof", task=fake_task, args=[], kwargs={})
        try:
            assert current_tenant_id.get() == "acme"
            assert sm_context.tenant_id == "acme"
            assert message_tenant(task=fake_task) == "acme"
            assert message_owner(task=fake_task) == "owner-1"
            assert sm_context.all_tenants is False
            ctx = get_log_context()
            assert ctx["job_tag"] == "legit"
            for forbidden in (
                "tenant_id",
                "sm_tenant_id",
                "sm_owner_id",
                "user_id",
                "all_tenants",
                "api_key",
            ):
                assert forbidden not in ctx
        finally:
            on_task_postrun(sender=fake_task, task_id="t-spoof", task=fake_task)

    def test_stamp_context_never_writes_authority_headers_or_hidden(self) -> None:
        headers: dict[str, Any] = {}
        with execution_context():
            sm_context.put("region", "us")
            sm_context.put_hidden("secret", "hidden-val")
            cid_token = correlation_id.set("cid-123")
            try:
                stamp_context(headers)
            finally:
                correlation_id.reset(cid_token)

        assert TENANT_HEADER not in headers
        assert OWNER_HEADER not in headers
        assert headers[CORRELATION_ID_HEADER] == "cid-123"
        assert headers[PUBLIC_CONTEXT_HEADER] == '{"region":"us"}'
        assert "hidden-val" not in str(headers)
