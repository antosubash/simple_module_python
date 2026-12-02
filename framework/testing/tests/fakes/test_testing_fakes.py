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
    def test_captures_enqueue_after_commit_without_running(
        self, captured_tasks: CapturedTasks
    ) -> None:
        import background_tasks
        from background_tasks.executions.after_commit import enqueue_after_commit

        captured_tasks.assert_not_enqueued()
        assert len(captured_tasks) == 0
        assert not captured_tasks

        tid1 = background_tasks.enqueue_after_commit(object(), "demo.first", 1, "a", flag=True)
        tid2 = enqueue_after_commit(object(), "demo.second", 2)

        assert tid1 and tid2 and tid1 != tid2
        assert len(captured_tasks) == 2
        assert bool(captured_tasks)

        matches = captured_tasks.assert_enqueued(
            "demo.first", args=(1, "a"), kwargs={"flag": True}, count=1
        )
        assert matches[0].task_id == tid1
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

    def test_captures_celery_send_task_and_apply_async(self, captured_tasks: CapturedTasks) -> None:
        from celery import current_app

        res = current_app.send_task("demo.direct", args=["x"], kwargs={"k": "v"}, countdown=5)
        assert res.id
        matches = captured_tasks.assert_enqueued(
            "demo.direct", args=("x",), kwargs={"k": "v"}, count=1
        )
        assert matches[0].options["countdown"] == 5

        @current_app.task(name="demo.applied")
        def _never_runs(value: int) -> int:
            raise AssertionError("task body should not execute under captured_tasks")

        applied = _never_runs.delay(42)
        assert applied.id
        captured_tasks.assert_enqueued(_never_runs, args=(42,), count=1)
