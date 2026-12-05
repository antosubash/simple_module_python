"""Build generation stays available without the development CLI."""

import re
from pathlib import Path

import pytest
import typer
from simple_module_hosting import host_cli
from typer.testing import CliRunner

# CI forces colour, so Rich splits option names with escape codes.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.mark.parametrize("host_dir", [None, "host/client_app"])
@pytest.mark.parametrize("npm_exits", [False, True])
@pytest.mark.parametrize("allow_removals", [False, True])
def test_build_generation_orders_steps_and_forwards_args(
    monkeypatch, host_dir, npm_exits, allow_removals
):
    calls = []

    def deps(host_client_app):
        calls.append(("deps", host_client_app))
        if npm_exits:
            raise typer.Exit(0)

    monkeypatch.setattr(host_cli, "sync_js_deps", deps)
    monkeypatch.setattr(host_cli, "gen_pages", lambda host_dir: calls.append(("pages", host_dir)))
    monkeypatch.setattr(
        host_cli, "gen_i18n", lambda allow_removals: calls.append(("i18n", allow_removals))
    )
    args = ["gen", "--for-build"]
    if host_dir:
        args += ["--host-dir", host_dir]
    if allow_removals:
        args.append("--allow-removals")
    result = CliRunner().invoke(host_cli.app, args)
    assert result.exit_code == 0, result.output
    client = Path(host_dir or "client_app")
    assert calls == [("deps", client), ("i18n", allow_removals), ("pages", client)]


@pytest.mark.parametrize("stage", ["sync_js_deps", "gen_pages", "gen_i18n"])
def test_build_generation_stops_on_failure(monkeypatch, stage):
    calls = []

    def fail(*args, **kwargs):
        calls.append(stage)
        raise typer.Exit(7)

    stages = ["sync_js_deps", "gen_i18n", "gen_pages"]
    for name in stages:
        monkeypatch.setattr(host_cli, name, lambda *a, name=name, **kw: calls.append(name))
    monkeypatch.setattr(host_cli, stage, fail)
    result = CliRunner().invoke(host_cli.app, ["gen", "--for-build"])
    assert result.exit_code == 7, result.output
    assert calls == stages[: stages.index(stage) + 1]


def test_runtime_generation_requires_build_mode():
    result = CliRunner().invoke(host_cli.app, ["gen"])
    assert result.exit_code == 2
    assert "--for-build" in _ANSI.sub("", result.output)
