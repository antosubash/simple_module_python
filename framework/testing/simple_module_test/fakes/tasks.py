"""Background task capture fixture.

Soft-imports ``celery`` and intercepts dispatch at the Celery boundary
(``Celery.send_task`` and ``Task.apply_async``) so tests can assert on
enqueued tasks without executing eager task bodies or talking to a broker —
while preserving ``enqueue_after_commit`` transaction commit/rollback
semantics, Celery ``Signature`` arg/kwarg merging, and zero dependency on
plugin modules.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest


def _task_name(task: Any) -> str:
    if isinstance(task, str):
        return task
    for attr in ("name", "task"):
        value = getattr(task, attr, None)
        if isinstance(value, str) and value:
            return value
    return repr(task)


@dataclass(frozen=True)
class RecordedTaskCall:
    """One recorded Celery task dispatch."""

    name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    task: Any = None
    task_id: str = ""
    options: dict[str, Any] = field(default_factory=dict)


class CapturedTasks:
    """Recorder for Celery ``send_task`` / ``apply_async`` dispatches."""

    def __init__(self) -> None:
        self.calls: list[RecordedTaskCall] = []

    def __len__(self) -> int:
        return len(self.calls)

    def clear(self) -> None:
        """Forget all recorded calls so far."""
        self.calls.clear()

    def record(
        self,
        task: Any,
        *,
        args: Sequence[Any] | None = None,
        kwargs: Mapping[str, Any] | None = None,
        task_id: str | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> RecordedTaskCall:
        call = RecordedTaskCall(
            name=_task_name(task),
            args=tuple(args) if args else (),
            kwargs=dict(kwargs) if kwargs else {},
            task=task,
            task_id=task_id or str(uuid.uuid4()),
            options=dict(options) if options else {},
        )
        self.calls.append(call)
        return call

    def _for_task_name(self, target: str) -> list[RecordedTaskCall]:
        return [c for c in self.calls if c.name == target]

    def for_task(self, task: Any) -> list[RecordedTaskCall]:
        """Return every recorded call whose task name matches *task*."""
        return self._for_task_name(_task_name(task))

    def assert_enqueued(
        self,
        task: Any,
        *,
        args: Sequence[Any] | None = None,
        kwargs: Mapping[str, Any] | None = None,
        count: int | None = None,
    ) -> list[RecordedTaskCall]:
        """Assert that *task* was enqueued (optionally matching *args*, *kwargs*, *count*)."""
        target = _task_name(task)
        matches = self._for_task_name(target)
        if args is not None:
            expected_args = tuple(args)
            matches = [c for c in matches if c.args == expected_args]
        if kwargs is not None:
            expected_kwargs = dict(kwargs)
            matches = [c for c in matches if c.kwargs == expected_kwargs]

        if count is None:
            if not matches:
                recorded = [c.name for c in self.calls]
                raise AssertionError(
                    f"Expected task {target!r} to be enqueued"
                    f" (args={args!r}, kwargs={kwargs!r}); recorded={recorded!r}"
                )
        elif len(matches) != count:
            recorded = [(c.name, c.args, c.kwargs) for c in self.calls]
            raise AssertionError(
                f"Expected task {target!r} to be enqueued {count} time(s), "
                f"got {len(matches)}; recorded={recorded!r}"
            )
        return matches

    def assert_not_enqueued(self, task: Any | None = None) -> None:
        """Assert that *task* (or any task if ``None``) was not enqueued."""
        if task is None:
            if self.calls:
                recorded = [c.name for c in self.calls]
                raise AssertionError(f"Expected no tasks to be enqueued; recorded={recorded!r}")
            return
        target = _task_name(task)
        matches = self._for_task_name(target)
        if matches:
            raise AssertionError(
                f"Expected task {target!r} not to be enqueued, but saw {len(matches)} call(s)"
            )


@pytest.fixture
def captured_tasks(monkeypatch: pytest.MonkeyPatch) -> CapturedTasks:
    """Capture Celery task dispatches without executing them.

    Intercepts ``Celery.send_task`` and ``Task.apply_async`` (so ``Signature``
    merging and ``enqueue_after_commit`` transaction commit/rollback semantics
    both run unchanged while eager task bodies do not execute). Soft-imports
    ``celery``; yields an empty recorder when Celery is absent.
    """
    captured = CapturedTasks()

    def _send_task(
        self: Any,
        name: str,
        args: Any = None,
        kwargs: Any = None,
        countdown: Any = None,
        eta: Any = None,
        task_id: str | None = None,
        **options: Any,
    ) -> Any:
        if countdown is not None:
            options["countdown"] = countdown
        if eta is not None:
            options["eta"] = eta
        call = captured.record(
            name,
            args=args,
            kwargs=kwargs,
            task_id=task_id,
            options=options,
        )
        return SimpleNamespace(id=call.task_id)

    def _apply_async(
        self: Any,
        args: Any = None,
        kwargs: Any = None,
        task_id: str | None = None,
        producer: Any = None,
        link: Any = None,
        link_error: Any = None,
        shadow: Any = None,
        **options: Any,
    ) -> Any:
        del producer, link, link_error, shadow
        call = captured.record(
            self,
            args=args,
            kwargs=kwargs,
            task_id=task_id,
            options=options,
        )
        return SimpleNamespace(id=call.task_id)

    def _signature_apply_async(
        self: Any,
        args: Any = None,
        kwargs: Any = None,
        route_name: Any = None,
        **options: Any,
    ) -> Any:
        del route_name
        clean_options = {k: v for k, v in options.items() if v is not None}
        if args or kwargs or clean_options:
            merged_args, merged_kwargs, merged_options = self._merge(
                args or (), kwargs or {}, clean_options
            )
            merged_options = dict(merged_options)
        else:
            merged_args, merged_kwargs, merged_options = (
                self.args,
                self.kwargs,
                dict(self.options),
            )
        task_id = merged_options.pop("task_id", None)
        call = captured.record(
            self,
            args=merged_args,
            kwargs=merged_kwargs,
            task_id=task_id,
            options=merged_options,
        )
        return SimpleNamespace(id=call.task_id)

    with contextlib.suppress(ImportError):
        from celery import Celery, Task
        from celery.canvas import Signature

        monkeypatch.setattr(Celery, "send_task", _send_task)
        monkeypatch.setattr(Task, "apply_async", _apply_async)
        monkeypatch.setattr(Signature, "apply_async", _signature_apply_async)

    return captured


__all__ = ["CapturedTasks", "RecordedTaskCall", "captured_tasks"]
