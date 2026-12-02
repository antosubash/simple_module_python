"""Tests for ``smpy schedule list [--json]`` and ``smpy schedule run [--job NAME]``."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from simple_module_cli.cli import app as cli_app
from simple_module_cli.commands import schedule_cmd
from simple_module_core.runtime.schedule import ScheduledJob, ScheduleRegistry
from typer.testing import CliRunner

runner = CliRunner()


def _make_stub_app(jobs: list[ScheduledJob]) -> SimpleNamespace:
    registry = ScheduleRegistry()
    for job in jobs:
        registry.register(job)

    @asynccontextmanager
    async def _lifespan(_app):
        yield

    return SimpleNamespace(
        state=SimpleNamespace(
            sm=SimpleNamespace(
                schedules=registry,
                settings=SimpleNamespace(in_process_scheduler=False),
            )
        ),
        router=SimpleNamespace(lifespan_context=_lifespan),
    )


def test_schedule_list_json_emits_allowlisted_fields_on_stdout(monkeypatch) -> None:
    async def _noop() -> None:
        return None

    stub = _make_stub_app(
        [
            ScheduledJob(
                name="demo.sync",
                handler=_noop,
                interval_seconds=120.0,
                scope="per_tenant",
                ttl=60.0,
                timeout=30.0,
                run_on_shutdown=False,
                jitter_fraction=0.1,
                module="Demo",
                description="Sync demo records",
            )
        ]
    )
    monkeypatch.setattr(schedule_cmd, "_load_app", lambda spec, *, offline: stub)

    res = runner.invoke(cli_app, ["schedule", "list", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data == {
        "ok": True,
        "count": 1,
        "schedules": [
            {
                "name": "demo.sync",
                "module": "Demo",
                "scope": "per_tenant",
                "interval_seconds": 120.0,
                "ttl": 60.0,
                "timeout": 30.0,
                "run_on_shutdown": False,
                "jitter_fraction": 0.1,
                "description": "Sync demo records",
            }
        ],
        "error": None,
    }


def test_schedule_run_executes_named_job_and_rejects_unknown(monkeypatch) -> None:
    async def _noop() -> None:
        return None

    stub = _make_stub_app(
        [
            ScheduledJob(
                name="demo.once",
                handler=_noop,
                interval_seconds=60.0,
                scope="platform",
                ttl=30.0,
                timeout=10.0,
            )
        ]
    )
    monkeypatch.setattr(schedule_cmd, "_load_app", lambda spec, *, offline: stub)

    called: list[str | None] = []

    async def _fake_execute(host_app, job_name):
        called.append(job_name)
        return [SimpleNamespace(name=job_name or "demo.once", status="succeeded", error=None)]

    monkeypatch.setattr(schedule_cmd, "_execute_one_shot", _fake_execute)

    res = runner.invoke(cli_app, ["schedule", "run", "--job", "demo.once"])
    assert res.exit_code == 0, res.output
    assert called == ["demo.once"]
    assert "demo.once: succeeded" in res.stdout

    missing = runner.invoke(cli_app, ["schedule", "run", "--job", "unknown.job"])
    assert missing.exit_code == 1


def test_schedule_run_exits_nonzero_on_lease_outage(monkeypatch) -> None:
    async def _noop() -> None:
        return None

    stub = _make_stub_app(
        [
            ScheduledJob(
                name="demo.outage",
                handler=_noop,
                interval_seconds=60.0,
                scope="platform",
                ttl=30.0,
                timeout=10.0,
            )
        ]
    )
    monkeypatch.setattr(schedule_cmd, "_load_app", lambda spec, *, offline: stub)

    async def _fake_outage(_app, _job_name):
        return [
            SimpleNamespace(
                name="demo.outage", status="skipped_lease_error", error="ConnectionError"
            )
        ]

    monkeypatch.setattr(schedule_cmd, "_execute_one_shot", _fake_outage)
    res = runner.invoke(cli_app, ["schedule", "run"])
    assert res.exit_code == 1
    assert "skipped_lease_error" in res.stdout


def test_schedule_invalid_app_spec_reports_clean_error_in_json_and_text() -> None:
    json_res = runner.invoke(cli_app, ["schedule", "list", "--json", "--app", "not_a_valid_spec"])
    assert json_res.exit_code == 1
    payload = json.loads(json_res.stdout)
    assert payload["ok"] is False
    assert "invalid --app value" in payload["error"]

    text_res = runner.invoke(cli_app, ["schedule", "list", "--app", "not_a_valid_spec"])
    assert text_res.exit_code == 1
    assert "invalid --app value" in text_res.output


def test_schedule_run_app_loads_online(tmp_path, monkeypatch) -> None:
    mod_file = tmp_path / "custom_sched_host.py"
    mod_file.write_text(
        "from contextlib import asynccontextmanager\n"
        "from types import SimpleNamespace\n"
        "from simple_module_core.runtime.schedule import ScheduledJob, ScheduleRegistry\n"
        "from simple_module_hosting.boot.host import _OFFLINE_EXPORT\n"
        "SEEN_OFFLINE = None\n"
        "def make_app():\n"
        "    global SEEN_OFFLINE\n"
        "    SEEN_OFFLINE = _OFFLINE_EXPORT.get()\n"
        "    reg = ScheduleRegistry()\n"
        "    async def _noop(): return None\n"
        "    reg.register(ScheduledJob(\n"
        "        name='custom.job', handler=_noop, interval_seconds=60.0,\n"
        "        scope='platform', ttl=30.0, timeout=10.0,\n"
        "    ))\n"
        "    @asynccontextmanager\n"
        "    async def _ls(_a): yield\n"
        "    sm = SimpleNamespace(\n"
        "        schedules=reg,\n"
        "        settings=SimpleNamespace(in_process_scheduler=True),\n"
        "    )\n"
        "    return SimpleNamespace(\n"
        "        openapi=lambda: {},\n"
        "        state=SimpleNamespace(sm=sm),\n"
        "        router=SimpleNamespace(lifespan_context=_ls),\n"
        "    )\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))

    async def _fake_execute(host_app, _job_name):
        assert host_app.state.sm.settings.in_process_scheduler is False
        return [SimpleNamespace(name="custom.job", status="succeeded", error=None)]

    monkeypatch.setattr(schedule_cmd, "_execute_one_shot", _fake_execute)
    res = runner.invoke(cli_app, ["schedule", "run", "--app", "custom_sched_host:make_app"])
    assert res.exit_code == 0, res.output
    import sys

    assert sys.modules["custom_sched_host"].SEEN_OFFLINE is False


def test_schedule_run_refuses_when_first_run_setup_pending(monkeypatch) -> None:
    async def _noop() -> None:
        return None

    stub = _make_stub_app(
        [
            ScheduledJob(
                name="demo.pending",
                handler=_noop,
                interval_seconds=60.0,
                scope="platform",
                ttl=30.0,
                timeout=10.0,
            )
        ]
    )
    stub.state.deferred_startup = [object()]
    monkeypatch.setattr(schedule_cmd, "_load_app", lambda spec, *, offline: stub)

    res = runner.invoke(cli_app, ["schedule", "run"])
    assert res.exit_code == 1
    assert "pending" in res.output
