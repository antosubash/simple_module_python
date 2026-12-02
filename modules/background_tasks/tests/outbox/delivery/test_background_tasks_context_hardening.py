"""Hardening tests for Celery/Outbox ExecutionContext propagation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from background_tasks.executions.context_propagation import (
    CORRELATION_ID_HEADER,
    OUTBOX_CONTEXT_KEY,
    PUBLIC_CONTEXT_HEADER,
    extract_task_context,
    pack_outbox_context,
    restored_outbox_context,
    stamp_context,
    unpack_outbox_context,
)
from simple_module_core.runtime.context import MAX_PUBLIC_BYTES, execution_context
from simple_module_core.runtime.correlation import correlation_id
from simple_module_core.runtime.memo import in_request_memo_scope, request_memo_scope, request_once


@dataclass
class _LegacyEventWithReservedField:
    __sm_context__: dict[str, Any]
    name: str


class TestCeleryHeaderHardening:
    def test_sm_context_header_is_json_text_safe_for_redis_and_amqp(self) -> None:
        long_key = "k" * 300
        huge_int = 2**80
        headers: dict[str, Any] = {}
        with execution_context(
            public={
                "__type__": "custom",
                "__value__": "raw",
                long_key: "ok",
                "big_num": huge_int,
            }
        ):
            stamp_context(headers)

        raw_header = headers[PUBLIC_CONTEXT_HEADER]
        assert isinstance(raw_header, str)
        decoded = json.loads(raw_header)
        assert decoded["__type__"] == "custom"
        assert decoded["__value__"] == "raw"
        assert decoded[long_key] == "ok"
        assert decoded["big_num"] == huge_int

        task = SimpleNamespace(request=SimpleNamespace(headers=headers))
        _, extracted = extract_task_context(task)
        assert extracted == decoded

    def test_prefilled_headers_are_normalized_and_active_cid_wins(self) -> None:
        jwt_key = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig1234567890"
        headers: dict[str, Any] = {
            CORRELATION_ID_HEADER: "spoofed-cid",
            PUBLIC_CONTEXT_HEADER: {
                "api_key": "secret-123",
                jwt_key: "val",
                "bad_float": float("nan"),
                "huge": "x" * (MAX_PUBLIC_BYTES + 10),
                "kept": "yes",
            },
        }
        with execution_context(public={"active": "1"}):
            cid_token = correlation_id.set("active-cid")
            try:
                stamp_context(headers)
            finally:
                correlation_id.reset(cid_token)

        assert headers[CORRELATION_ID_HEADER] == "active-cid"
        parsed = json.loads(headers[PUBLIC_CONTEXT_HEADER])
        assert parsed == {"active": "1", "kept": "yes"}
        assert "api_key" not in parsed
        assert jwt_key not in parsed

    def test_invalid_prefilled_headers_are_removed_when_no_active_context(self) -> None:
        headers: dict[str, Any] = {
            CORRELATION_ID_HEADER: "bad\nid\r\n",
            PUBLIC_CONTEXT_HEADER: {"password": "secret"},
        }
        stamp_context(headers)
        assert CORRELATION_ID_HEADER not in headers
        assert PUBLIC_CONTEXT_HEADER not in headers


class TestOutboxContextHardening:
    def test_legacy_event_field_named_sm_context_is_never_overwritten_or_stripped(self) -> None:
        payload = {OUTBOX_CONTEXT_KEY: {"user_data": 1}, "name": "keep"}
        with execution_context(public={"feature": "billing"}):
            packed = pack_outbox_context(payload)
        assert packed == payload

        reserved = frozenset(_LegacyEventWithReservedField.__dataclass_fields__)
        clean, cid, public = unpack_outbox_context(packed, reserved_fields=reserved)
        assert clean == payload
        assert cid is None
        assert public == {}

        # Even without reserved_fields, a legacy dict without the envelope sentinel is untouched.
        clean2, cid2, public2 = unpack_outbox_context(payload)
        assert clean2 == payload
        assert cid2 is None
        assert public2 == {}

    def test_jwt_key_is_dropped_from_outbox_metadata(self) -> None:
        jwt_key = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig1234567890"
        with execution_context(public={jwt_key: "val", "safe": "ok"}):
            packed = pack_outbox_context({"order_id": "1"})
        assert jwt_key not in str(packed)
        clean, _, public = unpack_outbox_context(packed)
        assert clean == {"order_id": "1"}
        assert public == {"safe": "ok"}

    async def test_restored_outbox_context_suspends_request_memo_scope(self) -> None:
        calls = 0

        @request_once
        async def load_value() -> int:
            nonlocal calls
            calls += 1
            return calls

        with request_memo_scope():
            assert await load_value() == 1
            assert await load_value() == 1
            with restored_outbox_context("cid-outbox", {"source": "outbox"}):
                assert not in_request_memo_scope()
                assert await load_value() == 2
                assert await load_value() == 3
            assert in_request_memo_scope()
            assert await load_value() == 1
