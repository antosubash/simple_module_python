"""Tests for incremental ``smpy gen`` with nested npm workspace members."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _setup_workspace_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, deps: dict[str, str] | None
) -> tuple[Path, Path, Path]:
    from simple_module_cli.commands import gen_cmd
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_hosting.config.settings import Settings

    ws_root = tmp_path / "repo"
    app_root = ws_root / "apps" / "demo"
    client = app_root / "client_app"
    client.mkdir(parents=True)
    (ws_root / "package.json").write_text('{"workspaces": ["apps/*/client_app"]}')
    (client / "package.json").write_text("{}")
    pkg = app_root / "modules/widget/widget"
    (pkg / "pages").mkdir(parents=True)
    (pkg.parent / "pyproject.toml").write_text("[project]\nname = 'widget'\n")
    (pkg / "__init__.py").write_text("")
    (pkg / "module.py").write_text("# module\n")
    (pkg / "pages/Browse.tsx").write_text("export default () => null;")
    (pkg / "pages/api.generated.ts").write_text("// initial\n")
    (pkg / "locales").mkdir()
    (pkg / "locales/en.json").write_text('{"hello": "Hello"}')
    pkg_json = {"dependencies": deps} if deps is not None else {}
    import json

    (pkg.parent / "package.json").write_text(json.dumps(pkg_json))
    (app_root / "packages/i18n/src").mkdir(parents=True)
    monkeypatch.syspath_prepend(str(pkg.parent))
    monkeypatch.delitem(sys.modules, "widget", raising=False)
    monkeypatch.chdir(app_root)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(app_root))
    module_cls = type("Widget", (ModuleBase,), {"__module__": "widget.module"})
    module_cls.meta = ModuleMeta(name="Widget", version="1", route_prefix="/widget")
    modules = [module_cls()]
    monkeypatch.setattr(gen_cmd, "_settings_and_modules", lambda: (Settings(), modules))
    monkeypatch.setattr(
        "simple_module_cli.commands.openapi_cmd._build_app",
        lambda _: SimpleNamespace(openapi=lambda: {"paths": {}}),
    )
    monkeypatch.setattr(
        "simple_module_cli.tooling.openapi_types.tool_command", lambda _: (["tool"], None)
    )
    monkeypatch.setattr(
        "simple_module_cli.tooling.openapi_types.render", lambda *a: "// generated\n"
    )
    return ws_root, app_root, client


def test_nested_workspace_member_tracks_ancestor_hoisted_dep(tmp_path, monkeypatch):
    """A flat app whose client_app is a member of an ancestor npm workspace must
    fingerprint the ancestor workspace's lockfile and hoisted node_modules."""
    from simple_module_cli.commands import gen_cmd

    ws_root, app_root, _ = _setup_workspace_project(
        tmp_path, monkeypatch, deps={"widget-dep": "^1"}
    )
    monkeypatch.setattr(
        "simple_module_hosting.frontend._npm_workspaces.resolve_npm_install_context",
        lambda _client, *, repo_root=None, has_workspaces=None, npm=None: (
            ws_root.resolve(),
            ["--workspace", "apps/demo/client_app"],
        ),
    )

    hoisted = ws_root / "node_modules/widget-dep/package.json"

    def sync(_client_app, _deps, *, install_context=None):
        hoisted.parent.mkdir(parents=True, exist_ok=True)
        hoisted.write_text('{"version": "1.0.0"}')

    monkeypatch.setattr(gen_cmd, "_sync_deps", sync)

    assert gen_cmd.run_generation(app_root) == ["deps", "i18n", "pages", "api"]
    assert gen_cmd.run_generation(app_root) == []
    hoisted.unlink()
    assert gen_cmd.run_generation(app_root) == ["deps"]


def test_run_generation_resolves_npm_context_once_and_skips_when_no_deps(tmp_path, monkeypatch):
    from simple_module_cli.commands import gen_cmd
    from simple_module_hosting import host_cli

    ws_root, app_root, _ = _setup_workspace_project(tmp_path, monkeypatch, deps=None)
    calls = 0
    discovery_calls = 0
    from simple_module_hosting.frontend import manifest as host_manifest

    orig_discover = host_manifest.repo_root_and_workspaces_from_client_app

    def counting_discover(client):
        nonlocal discovery_calls
        discovery_calls += 1
        return orig_discover(client)

    def counting_resolve(client, *, repo_root=None, has_workspaces=None, npm=None):
        nonlocal calls
        calls += 1
        return ws_root.resolve(), ["--workspace", "apps/demo/client_app"]

    monkeypatch.setattr(
        host_manifest, "repo_root_and_workspaces_from_client_app", counting_discover
    )
    monkeypatch.setattr(
        "simple_module_hosting.frontend._npm_workspaces.resolve_npm_install_context",
        counting_resolve,
    )
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.resolve_npm_install_context",
        counting_resolve,
    )

    # Zero JS dependencies -> no npm probe, and deps-stage check skips workspace discovery
    # (only write_module_pages_manifest calls repo_root_from_client_app during the pages step).
    assert gen_cmd.run_generation(app_root) == ["deps", "i18n", "pages", "api"]
    assert calls == 0
    assert discovery_calls == 1
    assert gen_cmd.run_generation(app_root) == []
    assert discovery_calls == 1

    # Adding JS dependencies resolves the workspace context once across gen_cmd + host_cli
    # and parses the workspace package.json only once.
    ws_pkg = (ws_root / "package.json").resolve()
    reads = 0
    original_read_text = Path.read_text

    def counting_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal reads
        if self.resolve() == ws_pkg:
            reads += 1
        return original_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    (app_root / "modules/widget/package.json").write_text('{"dependencies": {"widget-dep": "^1"}}')
    monkeypatch.setattr(host_cli.shutil, "which", lambda _n: "npm")
    hoisted = ws_root / "node_modules/widget-dep/package.json"

    def fake_npm(cmd, *, cwd, check=False):
        hoisted.parent.mkdir(parents=True, exist_ok=True)
        hoisted.write_text('{"version": "1.0.0"}')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(host_cli.subprocess, "run", fake_npm)
    assert gen_cmd.run_generation(app_root) == ["deps"]
    assert calls == 1
    assert reads == 1


def test_nested_workspace_member_with_real_npm(tmp_path, monkeypatch):
    if shutil.which("npm") is None:
        pytest.skip("npm is required for real workspace glob resolution")
    from simple_module_cli.commands import gen_cmd

    ws_root, app_root, _ = _setup_workspace_project(
        tmp_path, monkeypatch, deps={"widget-dep": "^1"}
    )
    hoisted = ws_root / "node_modules/widget-dep/package.json"
    seen_contexts: list[tuple[Path, list[str]] | None] = []

    def sync(_client_app, _deps, *, install_context=None):
        seen_contexts.append(install_context)
        hoisted.parent.mkdir(parents=True, exist_ok=True)
        hoisted.write_text('{"version": "1.0.0"}')

    monkeypatch.setattr(gen_cmd, "_sync_deps", sync)
    assert gen_cmd.run_generation(app_root) == ["deps", "i18n", "pages", "api"]
    assert seen_contexts == [(ws_root.resolve(), ["--workspace", "apps/demo/client_app"])]
    # Second run is a clean cache hit.
    assert gen_cmd.run_generation(app_root) == []
    # Removing the hoisted dependency invalidates only the deps stage.
    hoisted.unlink()
    assert gen_cmd.run_generation(app_root) == ["deps"]
