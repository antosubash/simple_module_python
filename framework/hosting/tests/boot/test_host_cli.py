"""Smoke tests for the simple_module_hosting host_cli Typer plugin."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import typer
from simple_module_hosting.host_cli import app
from typer.testing import CliRunner


def test_app_is_typer_instance() -> None:
    assert isinstance(app, typer.Typer)


def test_help_lists_gen_pages_and_sync_js_deps() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "gen-pages" in result.output
    assert "sync-js-deps" in result.output


def test_gen_pages_errors_on_missing_client_app(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["gen-pages", "--host-dir", str(tmp_path / "does-not-exist")])
    assert result.exit_code != 0
    assert "not found" in result.output.lower() or "not found" in (result.stderr or "").lower()


def test_gen_pages_reports_manifest_error_without_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> None:
        raise ValueError("duplicate page 'X'")

    monkeypatch.setattr("simple_module_hosting.host_cli.write_module_pages_manifest", _boom)
    result = CliRunner().invoke(app, ["gen-pages", "--host-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "ERROR: duplicate page 'X'" in result.output
    assert not isinstance(result.exception, ValueError)


@pytest.mark.parametrize(
    "module_target",
    ["simple_module_hosting", "simple_module_hosting.host_cli"],
)
def test_python_dash_m_invocation_runs_cli(module_target: str) -> None:
    """Both ``python -m simple_module_hosting`` and ``...host_cli`` must invoke
    the Typer app — without ``__main__.py`` / a ``__name__ == "__main__"`` block
    these silently no-op'd, breaking the documented ``gen-pages`` workflow.
    """
    result = subprocess.run(
        [sys.executable, "-m", module_target, "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "gen-pages" in result.stdout


@pytest.mark.parametrize("skip", [False, True])
def test_gen_i18n_missing_package(tmp_path, monkeypatch, skip):
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    args = ["gen-i18n", "--skip-if-missing"] if skip else ["gen-i18n"]
    result = CliRunner().invoke(app, args)

    assert result.exit_code == (0 if skip else 1), result.output
    assert "@simple-module-py/i18n" in result.output
    if skip:
        assert result.output.splitlines() == [
            "Skipping gen-i18n: @simple-module-py/i18n not found."
        ]


@pytest.mark.parametrize("workspace_root", [True, False], ids=["workspace", "flat"])
def test_sync_js_deps_targets_the_workspace_only_when_one_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workspace_root: bool
) -> None:
    client_app = tmp_path / "client_app"
    client_app.mkdir()
    (client_app / "package.json").write_text("{}", encoding="utf-8")
    if workspace_root:
        (tmp_path / "package.json").write_text('{"workspaces": ["client_app"]}', encoding="utf-8")
    monkeypatch.setattr("simple_module_hosting.host_cli.discover_modules", list)
    monkeypatch.setattr("simple_module_hosting.host_cli.select_auth_provider", lambda m, _p: m)
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.collect_module_js_deps", lambda _m: {"x": {"dep": "^1"}}
    )
    monkeypatch.setattr("simple_module_hosting.host_cli.shutil.which", lambda _n: "npm")
    monkeypatch.setattr(
        "simple_module_hosting.frontend._npm_workspaces._subprocess_run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["npm"], 0, stdout=f"{client_app.resolve()}\n", stderr=""
        ),
    )

    result = CliRunner().invoke(
        app, ["sync-js-deps", "--host-client-app", str(client_app), "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert ("--workspace client_app" in result.output) is workspace_root


def test_sync_js_deps_isolates_nested_verify_host_from_parent_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DX-13: nested .smpy/verify-host/client_app inside a workspace ancestor must
    not pass --workspace (which fails with `No workspaces found`) and must pass
    --workspaces=false in cwd=client_app."""
    (tmp_path / "package.json").write_text(
        '{"workspaces": ["host/client_app", "modules/*"]}', encoding="utf-8"
    )
    client_app = tmp_path / "modules" / "my_feature" / ".smpy" / "verify-host" / "client_app"
    client_app.mkdir(parents=True)
    (client_app / "package.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr("simple_module_hosting.host_cli.discover_modules", list)
    monkeypatch.setattr("simple_module_hosting.host_cli.select_auth_provider", lambda m, _p: m)
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.collect_module_js_deps", lambda _m: {"x": {"dep": "^1"}}
    )
    monkeypatch.setattr("simple_module_hosting.host_cli.shutil.which", lambda _n: "npm")
    monkeypatch.setattr(
        "simple_module_hosting.frontend._npm_workspaces._subprocess_run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["npm"], 1, stdout="", stderr="npm error No workspaces found:\n"
        ),
    )
    calls: list[tuple[list[str], Path]] = []

    def fake_run(cmd: list[str], *, cwd: Path, check: bool = False) -> subprocess.CompletedProcess:
        calls.append((cmd, cwd))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("simple_module_hosting.host_cli.subprocess.run", fake_run)

    result = CliRunner().invoke(app, ["sync-js-deps", "--host-client-app", str(client_app)])

    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    cmd, cwd = calls[0]
    assert cwd == client_app.resolve()
    assert "--workspace" not in cmd
    assert "--workspaces=false" in cmd


@pytest.mark.parametrize(
    ("resolved_context", "rel", "expected_mode"),
    [
        ("root", "host/client_app", "member"),
        ("isolated", "modules/orders/.smpy/verify-host/client_app", "isolated"),
        ("flat", "client_app", "flat"),
    ],
)
def test_sync_js_deps_workspace_isolation_and_flat_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resolved_context: str,
    rel: str,
    expected_mode: str,
) -> None:
    client_app = tmp_path / rel
    client_app.mkdir(parents=True)
    (client_app / "package.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr("simple_module_hosting.host_cli.discover_modules", list)
    monkeypatch.setattr("simple_module_hosting.host_cli.select_auth_provider", lambda m, _p: m)
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.collect_module_js_deps", lambda _m: {"x": {"dep": "^1"}}
    )
    monkeypatch.setattr("simple_module_hosting.host_cli.shutil.which", lambda _n: "npm")
    context_map = {
        "root": (tmp_path.resolve(), ["--workspace", rel]),
        "isolated": (client_app.resolve(), ["--workspaces=false"]),
        "flat": (client_app.resolve(), []),
    }
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.resolve_npm_install_context",
        lambda _client, *, npm=None: context_map[resolved_context],
    )
    calls: list[tuple[list[str], Path]] = []

    def fake_run(cmd: list[str], *, cwd: Path, check: bool = False) -> subprocess.CompletedProcess:
        calls.append((cmd, cwd))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("simple_module_hosting.host_cli.subprocess.run", fake_run)

    result = CliRunner().invoke(app, ["sync-js-deps", "--host-client-app", str(client_app)])

    assert result.exit_code == 0, result.output
    cmd, cwd = calls[0]
    if expected_mode == "member":
        assert cwd == tmp_path.resolve()
        assert "--workspace" in cmd
        assert rel in cmd
    elif expected_mode == "isolated":
        assert cwd == client_app.resolve()
        assert "--workspace" not in cmd
        assert "--workspaces=false" in cmd
    else:
        assert cwd == client_app.resolve()
        assert "--workspace" not in cmd
        assert "--workspaces=false" not in cmd


def test_sync_module_js_deps_reuses_explicit_install_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.host_cli import sync_module_js_deps

    client_app = tmp_path / "host/client_app"
    client_app.mkdir(parents=True)
    monkeypatch.setattr("simple_module_hosting.host_cli.shutil.which", lambda _n: "npm")
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.resolve_npm_install_context",
        lambda *_a, **_kw: pytest.fail("should reuse explicit install_context"),
    )
    calls: list[tuple[list[str], Path]] = []
    monkeypatch.setattr(
        "simple_module_hosting.host_cli.subprocess.run",
        lambda cmd, *, cwd, check=False: (
            calls.append((cmd, cwd)) or subprocess.CompletedProcess(cmd, 0)
        ),
    )

    with pytest.raises(typer.Exit) as exc:
        sync_module_js_deps(
            client_app,
            {"x": {"dep": "^1"}},
            install_context=(tmp_path, ["--workspace", "host/client_app"]),
        )
    assert exc.value.exit_code == 0
    assert calls[0][1] == tmp_path
    assert [arg for arg in calls[0][0] if arg in ("--workspace", "host/client_app")] == [
        "--workspace",
        "host/client_app",
    ]


@pytest.mark.parametrize(
    ("app_rel", "parent_pyproject"),
    [("apps/demo", False), ("host", True)],
    ids=["nested-flat", "flat-named-host-under-non-workspace-pyproject"],
)
def test_typecheck_flat_app_under_npm_monorepo_scopes_module_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_rel: str, parent_pyproject: bool
) -> None:
    """Flat app inside an outer repo ignores outer modules/ but checks its own."""
    (tmp_path / "package.json").write_text(
        f'{{"workspaces": ["{app_rel}/client_app"]}}', encoding="utf-8"
    )
    if parent_pyproject:
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "outer"\n', encoding="utf-8")
    outer_mod = tmp_path / "modules/outer_mod"
    (outer_mod / "outer_mod").mkdir(parents=True)
    (outer_mod / "pyproject.toml").write_text('[project]\nname = "outer_mod"\n', encoding="utf-8")
    (outer_mod / "outer_mod/Page.tsx").write_text("export default () => null;\n", encoding="utf-8")

    demo = tmp_path / app_rel
    client_app = demo / "client_app"
    client_app.mkdir(parents=True)
    (demo / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (client_app / "package.json").write_text("{}", encoding="utf-8")
    (client_app / "tsconfig.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr("simple_module_hosting.host_cli.discover_modules", list)
    monkeypatch.setattr("simple_module_hosting.frontend.assets.framework_assets", list)
    monkeypatch.setattr(
        "simple_module_hosting.frontend.module_tsconfig.shutil.which", lambda _n: "npx"
    )
    monkeypatch.setattr(
        "simple_module_hosting.frontend.module_tsconfig.subprocess.run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0),
    )

    ok = CliRunner().invoke(app, ["typecheck", "--host-dir", str(client_app)])
    assert ok.exit_code == 0, ok.output

    # An undiscovered frontend module inside the flat app's own modules/ still fails coverage.
    inner_mod = demo / "modules/local_mod"
    (inner_mod / "local_mod").mkdir(parents=True)
    (inner_mod / "pyproject.toml").write_text('[project]\nname = "local_mod"\n', encoding="utf-8")
    (inner_mod / "local_mod/Page.tsx").write_text("export default () => null;\n", encoding="utf-8")
    fail = CliRunner().invoke(app, ["typecheck", "--host-dir", str(client_app)])
    assert fail.exit_code == 1
    assert "local_mod" in fail.output
