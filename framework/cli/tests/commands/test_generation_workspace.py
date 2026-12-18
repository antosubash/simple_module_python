"""Tests for incremental ``smpy gen`` with nested npm workspace members."""

from __future__ import annotations

import sys
from types import SimpleNamespace


def test_nested_workspace_member_tracks_ancestor_hoisted_dep(tmp_path, monkeypatch):
    """A flat app whose client_app is a member of an ancestor npm workspace must
    fingerprint the ancestor workspace's lockfile and hoisted node_modules."""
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
    (pkg.parent / "package.json").write_text('{"dependencies": {"widget-dep": "^1"}}')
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

    hoisted = ws_root / "node_modules/widget-dep/package.json"

    def sync(_client_app, _deps):
        hoisted.parent.mkdir(parents=True, exist_ok=True)
        hoisted.write_text('{"version": "1.0.0"}')

    monkeypatch.setattr(gen_cmd, "_sync_deps", sync)

    assert gen_cmd.run_generation(app_root) == ["deps", "i18n", "pages", "api"]
    assert gen_cmd.run_generation(app_root) == []
    hoisted.unlink()
    assert gen_cmd.run_generation(app_root) == ["deps"]
