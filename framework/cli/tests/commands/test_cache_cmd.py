"""Tests for ``smpy cache clear`` and ``smpy cache prune``."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from simple_module_cli.cli import app as cli_app
from simple_module_cli.commands import cache_cmd
from simple_module_core.cache.manager import CacheManager
from typer.testing import CliRunner

runner = CliRunner()


def _stub_app(manager: CacheManager) -> SimpleNamespace:
    @asynccontextmanager
    async def _lifespan(_app):
        yield

    return SimpleNamespace(
        state=SimpleNamespace(
            sm=SimpleNamespace(
                cache=manager,
                settings=SimpleNamespace(in_process_scheduler=False),
            )
        ),
        router=SimpleNamespace(lifespan_context=_lifespan),
    )


def test_cache_clear_and_prune_commands(monkeypatch, clock) -> None:
    import asyncio

    clock.freeze("2026-06-01T12:00:00+00:00")
    manager = CacheManager.in_memory(prefix="myapp")
    asyncio.run(manager.default().put("a", 1, 60))
    asyncio.run(manager.store().store.put_entry("other:t:1:x", "2", 60))
    stub = _stub_app(manager)
    monkeypatch.setattr(cache_cmd, "_load_app", lambda spec: stub)

    # Default clears only app prefix ("myapp:").
    res = runner.invoke(cli_app, ["cache", "clear", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["ok"] is True and data["deleted"] == 1
    assert asyncio.run(manager.store().store.get_entry("other:t:1:x")) is not None

    # --prefix targets a specific prefix; --all clears everything.
    asyncio.run(manager.default().put("b", 2, 60))
    res_pref = runner.invoke(cli_app, ["cache", "clear", "--prefix", "myapp:t:default:"])
    assert res_pref.exit_code == 0
    assert "Cleared 1 cache entry." in res_pref.stdout

    res_all = runner.invoke(cli_app, ["cache", "clear", "--all", "--json"])
    assert res_all.exit_code == 0
    assert json.loads(res_all.stdout)["deleted"] == 1

    # Conflicting flags fail cleanly.
    bad = runner.invoke(cli_app, ["cache", "clear", "--all", "--prefix", "x", "--json"])
    assert bad.exit_code == 1
    assert json.loads(bad.stdout)["ok"] is False

    # Prune deletes expired rows.
    asyncio.run(manager.default().put("old", 1, 5))
    clock.advance(seconds=10)
    res_prune = runner.invoke(cli_app, ["cache", "prune", "--json"])
    assert res_prune.exit_code == 0
    assert json.loads(res_prune.stdout)["deleted"] == 1


def test_cache_invalid_app_spec_reports_error() -> None:
    res = runner.invoke(cli_app, ["cache", "prune", "--app", "invalid_spec", "--json"])
    assert res.exit_code == 1
    payload = json.loads(res.stdout)
    assert payload["ok"] is False
    assert "invalid --app value" in payload["error"]
