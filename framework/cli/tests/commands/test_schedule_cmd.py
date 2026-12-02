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
