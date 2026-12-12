"""Host lifecycle installs and restores Celery's process-wide default app (#1401)."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from background_tasks.core import _lifecycle as lifecycle_mod
from background_tasks.core.services import BackgroundTasksServices
from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.worker import celery_app as celery_app_mod
from background_tasks.worker.tenant_celery import TenantCelery
from celery import Celery, _state, current_app


def _other_thread_app() -> Celery:
    seen: list[Celery] = []
    t = threading.Thread(target=lambda: seen.append(current_app._get_current_object()))
    t.start()
    t.join(timeout=5.0)
    return seen[0]


def _fake_host_app(queue: str) -> Any:
    services = BackgroundTasksServices(
        settings=BackgroundTasksSettings(
            broker_url="memory://",
            result_backend="cache+memory://",
            task_default_queue=queue,
            broadcast_invalidations=False,
        )
    )
    sm = SimpleNamespace(
        settings=SimpleNamespace(
            database_url="sqlite+aiosqlite:///:memory:",
            multi_tenant=False,
            default_tenant="",
            db_pool_timeout=30,
            db_connect_timeout=10,
            db_statement_timeout_ms=0,
            db_idle_in_tx_timeout_ms=0,
            db_idle_session_timeout_ms=30_000,
        ),
        event_bus=SimpleNamespace(durable_transport=None),
        invalidation=SimpleNamespace(clear_transport=lambda: None),
        health_registry=SimpleNamespace(add=lambda _c: None),
    )
    return SimpleNamespace(state=SimpleNamespace(background_tasks=services, sm=sm))


async def test_lifecycle_installs_and_restores_default_app_with_ownership_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(celery_app_mod, "_discover_task_packages", list)
    monkeypatch.setattr(lifecycle_mod, "install_durable_transport", lambda _app: None)
    monkeypatch.setattr("background_tasks.logs.sink.install_log_sink", lambda _s: None)
    monkeypatch.setattr("background_tasks.logs.sink.uninstall_log_sink", lambda: None)

    async def _noop_async(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(lifecycle_mod, "start_invalidation_transport", _noop_async)

    prev_current = _state._tls.current_app
    prev_default = _state.default_app
    prior = TenantCelery("prior-default", broker="memory://", set_as_current=False)
    try:
        prior.set_default()
        _state._set_current_app(None)

        # Single-host lifecycle: startup installs default for other threads, shutdown restores both.
        host1 = _fake_host_app(f"host1-q-{uuid4()}")
        await lifecycle_mod.startup(host1, "background_tasks")
        assert _other_thread_app() is host1.state.background_tasks.celery
        assert current_app._get_current_object() is host1.state.background_tasks.celery
        await lifecycle_mod.shutdown(host1)
        assert _other_thread_app() is prior
        assert current_app._get_current_object() is prior

        # Overlapping hosts: shutting down the older host must not clobber the newer host's default,
        # and shutting down the newer host afterwards must restore *prior* (not the closed host2).
        host2 = _fake_host_app(f"host2-q-{uuid4()}")
        host3 = _fake_host_app(f"host3-q-{uuid4()}")
        await lifecycle_mod.startup(host2, "background_tasks")
        await lifecycle_mod.startup(host3, "background_tasks")
        assert _other_thread_app() is host3.state.background_tasks.celery
        await lifecycle_mod.shutdown(host2)
        assert _other_thread_app() is host3.state.background_tasks.celery
        await lifecycle_mod.shutdown(host3)
        assert _other_thread_app() is prior
        assert current_app._get_current_object() is prior
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
        prior.close()


async def test_deferred_startup_failure_restores_default_and_retry_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(celery_app_mod, "_discover_task_packages", list)
    monkeypatch.setattr(lifecycle_mod, "install_durable_transport", lambda _app: None)
    monkeypatch.setattr("background_tasks.logs.sink.install_log_sink", lambda _s: None)
    monkeypatch.setattr("background_tasks.logs.sink.uninstall_log_sink", lambda: None)

    attempts = 0

    async def _fail_once(*_a: Any, **_kw: Any) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("Invalidation broadcasting awaits settings table migrations")

    monkeypatch.setattr(lifecycle_mod, "start_invalidation_transport", _fail_once)

    prev_current = _state._tls.current_app
    prev_default = _state.default_app
    prior = TenantCelery("prior-default", broker="memory://", set_as_current=False)
    try:
        prior.set_default()
        _state._set_current_app(None)
        host = _fake_host_app(f"deferred-q-{uuid4()}")

        with pytest.raises(RuntimeError, match="awaits settings table migrations"):
            await lifecycle_mod.startup(host, "background_tasks")
        assert host.state.background_tasks.celery is None
        assert _other_thread_app() is prior
        assert current_app._get_current_object() is prior

        await lifecycle_mod.startup(host, "background_tasks")
        assert _other_thread_app() is host.state.background_tasks.celery
        await lifecycle_mod.shutdown(host)
        assert _other_thread_app() is prior
        assert current_app._get_current_object() is prior
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
        prior.close()


async def test_cancelled_startup_and_shutdown_restore_default_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(celery_app_mod, "_discover_task_packages", list)
    monkeypatch.setattr(lifecycle_mod, "install_durable_transport", lambda _app: None)
    monkeypatch.setattr("background_tasks.logs.sink.install_log_sink", lambda _s: None)
    monkeypatch.setattr("background_tasks.logs.sink.uninstall_log_sink", lambda: None)

    async def _cancel_startup(*_a: Any, **_kw: Any) -> None:
        raise asyncio.CancelledError

    async def _noop_async(*_a: Any, **_kw: Any) -> None:
        return None

    prev_current = _state._tls.current_app
    prev_default = _state.default_app
    prior = TenantCelery("prior-default", broker="memory://", set_as_current=False)
    try:
        prior.set_default()
        _state._set_current_app(None)

        monkeypatch.setattr(lifecycle_mod, "start_invalidation_transport", _cancel_startup)
        cancelled_host = _fake_host_app(f"cancel-start-q-{uuid4()}")
        with pytest.raises(asyncio.CancelledError):
            await lifecycle_mod.startup(cancelled_host, "background_tasks")
        assert cancelled_host.state.background_tasks.celery is None
        assert _other_thread_app() is prior
        assert current_app._get_current_object() is prior

        # Subsequent host starts cleanly, then shutdown is cancelled mid-drain.
        monkeypatch.setattr(lifecycle_mod, "start_invalidation_transport", _noop_async)
        host = _fake_host_app(f"cancel-stop-q-{uuid4()}")
        await lifecycle_mod.startup(host, "background_tasks")
        assert _other_thread_app() is host.state.background_tasks.celery

        monkeypatch.setattr(
            "background_tasks.worker._signal_support.drain_signal_writes", _cancel_startup
        )
        with pytest.raises(asyncio.CancelledError):
            await lifecycle_mod.shutdown(host)
        assert _other_thread_app() is prior
        assert current_app._get_current_object() is prior
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
        prior.close()


def test_overlapping_hosts_on_separate_threads_restore_each_threads_current_app() -> None:
    from concurrent.futures import ThreadPoolExecutor

    prev_current = _state._tls.current_app
    prev_default = _state.default_app
    base_default = TenantCelery("base-default", broker="memory://", set_as_current=False)
    created: list[Celery] = []

    def _start(label: str) -> tuple[Celery, Celery]:
        prior_tls = TenantCelery(f"{label}-prior", broker="memory://", set_as_current=False)
        prior_tls.set_current()
        host = TenantCelery(f"{label}-host", broker="memory://")
        lifecycle_mod._push_default_app(host, previous_current=prior_tls)
        created.extend([prior_tls, host])
        return prior_tls, host

    try:
        base_default.set_default()
        with ThreadPoolExecutor(1) as t1, ThreadPoolExecutor(1) as t2:
            prior_a, host_a = t1.submit(_start, "a").result()
            prior_b, host_b = t2.submit(_start, "b").result()

            t2.submit(lifecycle_mod._pop_default_app, host_b).result()
            assert t2.submit(current_app._get_current_object).result() is prior_b
            assert _other_thread_app() is host_a

            t1.submit(lifecycle_mod._pop_default_app, host_a).result()
            assert t1.submit(current_app._get_current_object).result() is prior_a
            assert t2.submit(current_app._get_current_object).result() is prior_b
            assert _other_thread_app() is base_default
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
        for app in created:
            app.close()
        base_default.close()


@pytest.mark.parametrize("stop_order", [("b", "a"), ("a", "b")])
def test_external_default_preserved_across_host_shutdown_orders(
    stop_order: tuple[str, str],
) -> None:
    prev_current, prev_default = _state._tls.current_app, _state.default_app
    apps = {
        k: TenantCelery(k, broker="memory://", set_as_current=False)
        for k in ("base", "a", "ext", "b")
    }
    try:
        apps["base"].set_default()
        _state._set_current_app(None)
        apps["a"].set_current()
        lifecycle_mod._push_default_app(apps["a"], previous_current=None)
        apps["ext"].set_default()
        apps["ext"].set_current()
        apps["b"].set_current()
        lifecycle_mod._push_default_app(apps["b"], previous_current=apps["ext"])
        for key in stop_order:
            lifecycle_mod._pop_default_app(apps[key])
        assert _other_thread_app() is apps["ext"]
        assert _state._tls.current_app is apps["ext"]
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
        for app in apps.values():
            app.close()


async def test_factory_failure_restores_startup_thread_current_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        celery_app_mod,
        "_discover_task_packages",
        lambda: (_ for _ in ()).throw(RuntimeError("discovery boom")),
    )
    prev_current, prev_default = _state._tls.current_app, _state.default_app
    prior = TenantCelery("prior-cur", broker="memory://", set_as_current=False)
    try:
        prior.set_current()
        with pytest.raises(RuntimeError, match="discovery boom"):
            await lifecycle_mod.startup(_fake_host_app(f"fail-q-{uuid4()}"), "background_tasks")
        assert _state._tls.current_app is prior
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
        prior.close()
