"""Tests for unified ExecutionContext (sm_context)."""

from __future__ import annotations

import pytest
from simple_module_core.runtime.context import (
    MAX_PUBLIC_BYTES,
    MAX_PUBLIC_KEYS,
    RESERVED_AUTHORITY_KEYS,
    execution_context,
    reset_execution_context,
    sm_context,
)
from simple_module_core.runtime.correlation import correlation_id
from simple_module_db.models.listeners import current_user_id
from simple_module_db.scoping.tenancy import all_tenants, tenant_context


class TestBagsAndImmutability:
    def test_public_and_hidden_bags_are_isolated(self) -> None:
        secret_obj = {"raw_token": "super-secret"}
        with execution_context():
            sm_context.put("job_id", 42)
            sm_context.put("region", "eu")
            sm_context.put("dry_run", True)
            sm_context.put("ratio", 0.5)
            sm_context.put_hidden("secret_blob", secret_obj)

            assert dict(sm_context.public) == {
                "job_id": 42,
                "region": "eu",
                "dry_run": True,
                "ratio": 0.5,
            }
            assert sm_context.get("job_id") == 42
            assert sm_context.get("secret_blob") is None
            assert sm_context.get_hidden("secret_blob") is secret_obj
            assert sm_context.get("secret_blob", hidden=True) is secret_obj
            assert "secret_blob" not in sm_context.public

        assert dict(sm_context.public) == {}
        assert dict(sm_context.hidden) == {}

    def test_immutable_on_write_snapshots(self) -> None:
        with execution_context():
            sm_context.put("step", "one")
            snap1 = sm_context.snapshot()
            sm_context.put("step", "two")
            snap2 = sm_context.snapshot()

            assert snap1.public["step"] == "one"
            assert snap2.public["step"] == "two"
            with pytest.raises(TypeError):
                snap1.public["step"] = "mutated"  # type: ignore[index]

    @pytest.mark.parametrize("bad_value", [None, ["a"], {"a": 1}, object()])
    def test_public_rejects_non_primitives(self, bad_value: object) -> None:
        with execution_context(), pytest.raises(TypeError, match="primitive"):
            sm_context.put("k", bad_value)

    def test_public_rejects_nan_and_inf(self) -> None:
        with execution_context():
            with pytest.raises(ValueError):
                sm_context.put("x", float("nan"))
            with pytest.raises(ValueError):
                sm_context.put("x", float("inf"))

    def test_public_enforces_key_count_cap(self) -> None:
        with execution_context():
            for i in range(MAX_PUBLIC_KEYS):
                sm_context.put(f"k{i}", i)
            with pytest.raises(ValueError, match="maximum"):
                sm_context.put("overflow", 1)

    def test_public_enforces_byte_size_cap(self) -> None:
        # Exact serialized boundary: {"k":"<N bytes>"} -> overhead is len('{"k":""}') = 8 bytes.
        overhead = len('{"k":""}')
        with execution_context():
            sm_context.put("k", "x" * (MAX_PUBLIC_BYTES - overhead))
            assert len(sm_context.public["k"]) == MAX_PUBLIC_BYTES - overhead
        with execution_context(), pytest.raises(ValueError, match="bytes"):
            sm_context.put("k", "x" * (MAX_PUBLIC_BYTES - overhead + 1))

    def test_rejects_empty_key(self) -> None:
        with execution_context(), pytest.raises(ValueError, match="non-empty"):
            sm_context.put("", "val")


class TestAuthorityProjections:
    @pytest.mark.parametrize("reserved_key", sorted(RESERVED_AUTHORITY_KEYS))
    def test_put_rejects_reserved_authority_keys(self, reserved_key: str) -> None:
        with execution_context():
            with pytest.raises(ValueError, match=reserved_key):
                sm_context.put(reserved_key, "forged")
            with pytest.raises(ValueError, match=reserved_key):
                sm_context.put_hidden(reserved_key, "forged")

    def test_projections_read_live_authoritative_contextvars(self) -> None:
        assert sm_context.tenant_id is None
        assert sm_context.all_tenants is False
        assert sm_context.user_id is None
        assert sm_context.correlation_id == ""

        cid_token = correlation_id.set("cid-abc")
        user_token = current_user_id.set("user-7")
        try:
            with tenant_context("acme"):
                assert sm_context.tenant_id == "acme"
                assert sm_context.all_tenants is False
                assert sm_context.user_id == "user-7"
                assert sm_context.correlation_id == "cid-abc"

                with all_tenants():
                    assert sm_context.tenant_id is None
                    assert sm_context.all_tenants is True

                assert sm_context.tenant_id == "acme"
                assert sm_context.all_tenants is False
        finally:
            current_user_id.reset(user_token)
            correlation_id.reset(cid_token)

    def test_execution_context_isolation_and_inherit(self) -> None:
        with execution_context(public={"outer": "a"}, hidden={"h": 1}):
            with execution_context(public={"inner": "b"}, inherit=False):
                assert dict(sm_context.public) == {"inner": "b"}
                assert dict(sm_context.hidden) == {}
            assert dict(sm_context.public) == {"outer": "a"}
            assert dict(sm_context.hidden) == {"h": 1}

            with execution_context(public={"inner": "c"}, inherit=True):
                assert dict(sm_context.public) == {"outer": "a", "inner": "c"}
                assert dict(sm_context.hidden) == {"h": 1}
            assert dict(sm_context.public) == {"outer": "a"}

    def test_reset_execution_context_clears_state(self) -> None:
        sm_context.put("dangling", "yes")
        sm_context.put_hidden("secret", "yes")
        reset_execution_context()
        assert dict(sm_context.public) == {}
        assert dict(sm_context.hidden) == {}
