"""Tests for the Celery log-context layer."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from background_tasks.worker.log_context import (
    LogContextFilter,
    _signal_tokens,
    bind_task_context,
    get_log_context,
    install_log_filter,
)
from background_tasks.worker.signals import on_task_postrun, on_task_prerun


def _make_record() -> logging.LogRecord:
    return logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )


def _fake_task(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


@pytest.fixture(autouse=True)
def _reset_signal_tokens() -> None:
    """Clear the prerun/postrun bookkeeping in case a prior test panicked."""
    _signal_tokens.set(())


class TestBindTaskContext:
    def test_layers_identifiers_and_restores_on_exit(self) -> None:
        assert get_log_context() == {}

        with bind_task_context(job_id=42, batch_id="acme"):
            assert get_log_context() == {"job_id": 42, "batch_id": "acme"}

        assert get_log_context() == {}

    def test_rejects_reserved_authority_keys(self) -> None:
        with pytest.raises(ValueError, match="tenant_id"), bind_task_context(tenant_id="acme"):
            pass

    def test_nests_cleanly(self) -> None:
        with bind_task_context(job_id=1):
            with bind_task_context(step="ingest"):
                assert get_log_context() == {"job_id": 1, "step": "ingest"}
            assert get_log_context() == {"job_id": 1}

    def test_inner_shadows_outer_then_restores(self) -> None:
        with bind_task_context(job_id=1), bind_task_context(job_id=2):
            assert get_log_context()["job_id"] == 2
        assert get_log_context() == {}

    def test_restores_even_when_block_raises(self) -> None:
        with pytest.raises(RuntimeError, match="boom"), bind_task_context(job_id=99):
            raise RuntimeError("boom")
        assert get_log_context() == {}

    def test_rejects_keys_that_collide_with_logrecord_attrs(self) -> None:
        """`record.name` is the logger name; binding `name=...` would be shadowed."""
        with pytest.raises(ValueError, match="name"), bind_task_context(name="oops"):
            pass


class TestLogContextFilter:
    def test_injects_bound_keys_onto_record(self) -> None:
        log_filter = LogContextFilter()
        record = _make_record()

        with bind_task_context(task_id="t-1", task_name="reports.ingest", job_id=99):
            log_filter.filter(record)

        assert record.task_id == "t-1"
        assert record.task_name == "reports.ingest"
        assert record.job_id == 99

    def test_no_op_when_unbound(self) -> None:
        log_filter = LogContextFilter()
        record = _make_record()
        log_filter.filter(record)
        assert not hasattr(record, "task_id")
        assert not hasattr(record, "job_id")

    def test_does_not_overwrite_explicit_extra(self) -> None:
        log_filter = LogContextFilter()
        record = _make_record()
        record.job_id = "from-extra"

        with bind_task_context(job_id="from-context"):
            log_filter.filter(record)

        assert record.job_id == "from-extra"


class TestInstallLogFilter:
    def test_idempotent(self) -> None:
        scratch = logging.getLogger("bg_tasks_test_install")
        scratch.filters.clear()
        try:
            first = install_log_filter(scratch)
            second = install_log_filter(scratch)
            assert first is second
            count = sum(1 for f in scratch.filters if isinstance(f, LogContextFilter))
            assert count == 1
        finally:
            scratch.filters.clear()


class TestSignalBinding:
    def test_prerun_binds_and_postrun_unbinds(self, sync_sqlite: Path) -> None:
        task_id = str(uuid.uuid4())
        task = _fake_task("demo.ingest")

        assert get_log_context() == {}

        on_task_prerun(sender=task, task_id=task_id, task=task, args=[], kwargs={})

        assert get_log_context() == {"task_id": task_id, "task_name": "demo.ingest"}

        on_task_postrun(sender=task, task_id=task_id, task=task)

        assert get_log_context() == {}
        assert _signal_tokens.get() == ()

    def test_postrun_without_prerun_is_noop(self, sync_sqlite: Path) -> None:
        task = _fake_task("demo.detached")
        on_task_postrun(sender=task, task_id="never-bound", task=task)
        assert get_log_context() == {}

    def test_bind_task_context_layers_on_top_of_signal_binding(self, sync_sqlite: Path) -> None:
        task_id = str(uuid.uuid4())
        task = _fake_task("demo.layered")

        on_task_prerun(sender=task, task_id=task_id, task=task, args=[], kwargs={})
        try:
            with bind_task_context(job_id=7):
                assert get_log_context() == {
                    "task_id": task_id,
                    "task_name": "demo.layered",
                    "job_id": 7,
                }
            assert get_log_context() == {
                "task_id": task_id,
                "task_name": "demo.layered",
            }
        finally:
            on_task_postrun(sender=task, task_id=task_id, task=task)

    def test_log_context_filter_and_json_formatter_redact_credentials(self) -> None:
        import json

        from simple_module_core.runtime.context import execution_context, sm_context
        from simple_module_hosting.observability.logging import JsonFormatter

        log_filter = LogContextFilter()
        formatter = JsonFormatter()
        with execution_context():
            sm_context.put("entity_id", "Bearer super-secret-token-12345")
            sm_context.put("path", "https://user:pass@example.com/hook")
            record = logging.LogRecord("demo", logging.INFO, __file__, 1, "work", (), None)
            log_filter.filter(record)
            payload = json.loads(formatter.format(record))

        assert "super-secret-token-12345" not in payload["entity_id"]
        assert "pass" not in payload["path"]

    def test_prerun_handles_full_key_and_byte_caps_without_stranding_cid(
        self, sync_sqlite: Path
    ) -> None:
        from background_tasks.executions.context_propagation import PUBLIC_CONTEXT_HEADER
        from simple_module_core.runtime.context import MAX_PUBLIC_BYTES, MAX_PUBLIC_KEYS
        from simple_module_core.runtime.correlation import correlation_id

        prior_token = correlation_id.set("prior-cid")
        try:
            full_keys = {f"k{i}": i for i in range(MAX_PUBLIC_KEYS)}
            task = _fake_task("demo.full_keys")
            task.request = SimpleNamespace(
                is_eager=False, headers={PUBLIC_CONTEXT_HEADER: full_keys}
            )
            on_task_prerun(sender=task, task_id="tid-1", task=task, args=[], kwargs={})
            try:
                ctx = get_log_context()
                assert ctx["task_id"] == "tid-1"
                assert ctx["task_name"] == "demo.full_keys"
                assert len(ctx) <= MAX_PUBLIC_KEYS
            finally:
                on_task_postrun(sender=task, task_id="tid-1", task=task)
            assert correlation_id.get("") == "prior-cid"

            big_val = "x" * (MAX_PUBLIC_BYTES - 16)
            task2 = _fake_task("demo.full_bytes")
            task2.request = SimpleNamespace(
                is_eager=False,
                headers={PUBLIC_CONTEXT_HEADER: {"big": big_val, "small": "ok"}},
            )
            on_task_prerun(sender=task2, task_id="tid-2", task=task2, args=[], kwargs={})
            try:
                ctx2 = get_log_context()
                assert ctx2["task_id"] == "tid-2"
                assert ctx2["task_name"] == "demo.full_bytes"
            finally:
                on_task_postrun(sender=task2, task_id="tid-2", task=task2)
            assert correlation_id.get("") == "prior-cid"
        finally:
            correlation_id.reset(prior_token)

    def test_nested_eager_task_isolates_hidden_and_sensitive_public(
        self, sync_sqlite: Path
    ) -> None:
        from simple_module_core.runtime.context import execution_context, sm_context
        from simple_module_core.runtime.memo import in_request_memo_scope, request_memo_scope

        eager_task = _fake_task("demo.eager_child" + "\U0001f680" * 512)
        eager_task.request = SimpleNamespace(
            is_eager=True,
            headers={"sm_context": '{"bad":"\ud800"}'},
        )

        with (
            request_memo_scope(),
            execution_context(
                public={"safe": "yes", "api_key": "secret-val"},
                hidden={"raw_token": "parent-only"},
            ),
        ):
            assert in_request_memo_scope()
            on_task_prerun(
                sender=eager_task, task_id="t-eager", task=eager_task, args=[], kwargs={}
            )
            try:
                assert not in_request_memo_scope()
                assert dict(sm_context.hidden) == {}
                assert "api_key" not in sm_context.public
                assert sm_context.public["safe"] == "yes"
                assert sm_context.public["task_id"] == "t-eager"
                assert "task_name" not in sm_context.public  # exceeded JSON byte cap
            finally:
                on_task_postrun(sender=eager_task, task_id="t-eager", task=eager_task)
            assert in_request_memo_scope()
            assert sm_context.get_hidden("raw_token") == "parent-only"
            assert sm_context.public["api_key"] == "secret-val"
