"""Tests for ``override_flags`` and ``captured_tasks`` selective fakes."""

from __future__ import annotations

import pytest
from simple_module_core.web.feature_flags import FeatureFlagDefinition, FeatureFlagRegistry
from simple_module_test import CapturedTasks, FlagOverrides

FLAG_BETA = FeatureFlagDefinition(name="demo.beta", default_enabled=False)
FLAG_DEFAULT_ON = FeatureFlagDefinition(name="demo.on", default_enabled=True)


class TestFlagOverrides:
    def test_single_mapping_kwargs_and_tenant_overrides(self) -> None:
        registry = FeatureFlagRegistry()
        registry.add(FLAG_BETA)
        registry.add(FLAG_DEFAULT_ON)
        overrides = FlagOverrides(registry)

        assert not registry.is_enabled(FLAG_BETA.name)
        overrides(FLAG_BETA, True)
        assert registry.is_enabled(FLAG_BETA.name)

        overrides(FLAG_BETA, False, tenant_id="tenant-a")
        assert registry.is_enabled(FLAG_BETA.name)
        assert not registry.is_enabled(FLAG_BETA.name, tenant_id="tenant-a")
        assert registry.is_enabled(FLAG_BETA.name, tenant_id="tenant-b")

        overrides({FLAG_DEFAULT_ON: False}, simple_flag=True)
        assert not registry.is_enabled(FLAG_DEFAULT_ON.name)
        assert registry.is_enabled("simple_flag")

        overrides.restore()
        assert not registry.is_enabled(FLAG_BETA.name)
        assert not registry.is_enabled(FLAG_BETA.name, tenant_id="tenant-a")
        assert registry.is_enabled(FLAG_DEFAULT_ON.name)
        assert not registry.is_enabled("simple_flag")

    def test_context_manager_restores_previous_override(self) -> None:
        registry = FeatureFlagRegistry()
        registry.add(FLAG_BETA)
        registry.set_override(FLAG_BETA.name, True)
        overrides = FlagOverrides(registry)

        with overrides(FLAG_BETA, False):
            assert not registry.is_enabled(FLAG_BETA.name)
        assert registry.is_enabled(FLAG_BETA.name)

    def test_restore_inside_scope_does_not_resurrect_override(self) -> None:
        registry = FeatureFlagRegistry()
        registry.add(FLAG_BETA)
        overrides = FlagOverrides(registry)

        overrides.set(FLAG_BETA, True)
        assert registry.is_enabled(FLAG_BETA.name)

        with overrides(FLAG_BETA, False):
            assert not registry.is_enabled(FLAG_BETA.name)
            overrides.restore()
            assert not registry.is_enabled(FLAG_BETA.name)
            assert registry.system_override(FLAG_BETA.name) is None

        # Exiting the scope must not replay the stale True snapshot.
        assert not registry.is_enabled(FLAG_BETA.name)
        assert registry.system_override(FLAG_BETA.name) is None

    def test_overlapping_and_out_of_order_scopes_preserve_latest_active(self) -> None:
        registry = FeatureFlagRegistry()
        registry.add(FLAG_BETA)
        overrides = FlagOverrides(registry)

        # Setting the same flag inside a scope must survive scope exit, then restore on teardown.
        with overrides(FLAG_BETA, True):
            overrides.set(FLAG_BETA, False)
            assert registry.system_override(FLAG_BETA.name) is False
        assert registry.system_override(FLAG_BETA.name) is False
        overrides.restore()
        assert registry.system_override(FLAG_BETA.name) is None

        # Out-of-order manual scope restoration must not leak or resurrect prior values.
        first = overrides(FLAG_BETA, True)
        second = overrides(FLAG_BETA, False)
        first.restore()
        assert registry.system_override(FLAG_BETA.name) is False
        second.restore()
        assert registry.system_override(FLAG_BETA.name) is None
        overrides.restore()
        assert registry.system_override(FLAG_BETA.name) is None

    def test_clear_and_validation_errors(self) -> None:
        registry = FeatureFlagRegistry()
        registry.add(FLAG_BETA)
        registry.set_override(FLAG_BETA.name, True)
        overrides = FlagOverrides(registry)

        overrides.clear(FLAG_BETA)
        assert not registry.is_enabled(FLAG_BETA.name)
        overrides.restore()
        assert registry.is_enabled(FLAG_BETA.name)

        with pytest.raises(TypeError, match="enabled must be provided"):
            overrides(FLAG_BETA)
        with pytest.raises(TypeError, match="cannot be combined"):
            overrides({FLAG_BETA: True}, True)
        with pytest.raises(TypeError, match="Expected a FastAPI app"):
            FlagOverrides(object())

    async def test_override_flags_fixture_wires_into_app(
        self, app, override_flags: FlagOverrides
    ) -> None:
        registry: FeatureFlagRegistry = app.state.sm.feature_flags
        registry.add(FLAG_BETA)
        assert not registry.is_enabled(FLAG_BETA.name)

        override_flags(FLAG_BETA, True)
        assert registry.is_enabled(FLAG_BETA.name)

        with override_flags(FLAG_BETA, False, tenant_id="t1"):
            assert not registry.is_enabled(FLAG_BETA.name, tenant_id="t1")
        assert registry.is_enabled(FLAG_BETA.name, tenant_id="t1")


class TestCapturedTasks:
    def test_assertions_and_clear(self, captured_tasks: CapturedTasks) -> None:
        from celery import current_app

        captured_tasks.assert_not_enqueued()
        assert len(captured_tasks) == 0
        assert not captured_tasks

        res1 = current_app.send_task("demo.first", args=[1, "a"], kwargs={"flag": True})
        res2 = current_app.send_task("demo.second", args=[2])

        assert res1.id and res2.id and res1.id != res2.id
        assert len(captured_tasks) == 2
        assert bool(captured_tasks)

        matches = captured_tasks.assert_enqueued(
            "demo.first", args=(1, "a"), kwargs={"flag": True}, count=1
        )
        assert matches[0].task_id == res1.id
        assert len(captured_tasks.for_task("demo.second")) == 1

        with pytest.raises(AssertionError, match=r"Expected task 'demo\.missing'"):
            captured_tasks.assert_enqueued("demo.missing")
        with pytest.raises(AssertionError, match=r"2 time\(s\), got 1"):
            captured_tasks.assert_enqueued("demo.first", count=2)
        with pytest.raises(AssertionError, match=r"Expected task 'demo\.first' not to be enqueued"):
            captured_tasks.assert_not_enqueued("demo.first")
        with pytest.raises(AssertionError, match="Expected no tasks to be enqueued"):
            captured_tasks.assert_not_enqueued()

        captured_tasks.clear()
        captured_tasks.assert_not_enqueued()

    def test_captures_send_task_apply_async_and_signatures(
        self, captured_tasks: CapturedTasks
    ) -> None:
        from celery import current_app

        res = current_app.send_task("demo.direct", args=["x"], kwargs={"k": "v"}, countdown=5)
        assert res.id
        matches = captured_tasks.assert_enqueued(
            "demo.direct", args=("x",), kwargs={"k": "v"}, count=1
        )
        assert matches[0].options["countdown"] == 5

        @current_app.task(name="demo.applied")
        def _never_runs(*args: object, **kwargs: object) -> None:
            raise AssertionError("task body should not execute under captured_tasks")

        applied = _never_runs.delay(42)
        assert applied.id
        captured_tasks.assert_enqueued(_never_runs, args=(42,), count=1)

        # Mutable signature: Celery prepends dispatch-time args before stored partial args.
        mutable_sig = _never_runs.s(7, mode="a").set(queue="mail")
        sig_res = mutable_sig.apply_async(args=(42,), kwargs={"extra": True})
        assert sig_res.id
        sig_matches = captured_tasks.assert_enqueued(
            _never_runs, args=(42, 7), kwargs={"mode": "a", "extra": True}, count=1
        )
        assert sig_matches[0].options["queue"] == "mail"

        # Immutable signature: Celery ignores dispatch-time args and kwargs.
        immutable_sig = _never_runs.si(9, mode="fixed")
        immutable_sig.apply_async(args=(99,), kwargs={"ignored": True})
        captured_tasks.assert_enqueued(_never_runs, args=(9,), kwargs={"mode": "fixed"}, count=1)

        # Unregistered string signature routes through Celery.send_task.
        str_sig = current_app.signature("demo.unregistered", args=(3,)).set(queue="low")
        str_sig.apply_async(args=(1,))
        str_matches = captured_tasks.assert_enqueued("demo.unregistered", args=(1, 3), count=1)
        assert str_matches[0].options["queue"] == "low"

    def test_reused_signature_across_setup_and_teardown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from celery import Celery
        from simple_module_test.fakes.tasks import captured_tasks as captured_tasks_fixture

        celery_app = Celery("test_reused_signature", broker="memory://", set_as_current=False)
        celery_app.conf.task_always_eager = True
        runs: list[tuple[object, ...]] = []

        @celery_app.task(name="demo.reusable", shared=False)
        def _record_run(*args: object) -> str:
            runs.append(args)
            return "ran"

        sig = _record_run.s(7)
        # Prime the signature before capture is installed so Celery populates _apply_async.
        assert sig.apply_async(args=(1,)).result == "ran"
        assert runs == [(1, 7)]

        with monkeypatch.context() as mp:
            captured = captured_tasks_fixture.__wrapped__(mp)
            sig.apply_async(args=(2,))
            captured.assert_enqueued(_record_run, args=(2, 7), count=1)
            assert runs == [(1, 7)]

        # After teardown, reusing the same signature dispatches normally again.
        assert sig.apply_async(args=(3,)).result == "ran"
        assert runs == [(1, 7), (3, 7)]
