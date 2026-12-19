"""Tests for scaffolded Makefile `lint`, `typecheck-js`, and `dev-api` targets."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def _write_uv_stub(stub_bin: Path, uv_log: Path, *, fail_typecheck: bool = False) -> None:
    uv_stub = stub_bin / "uv"
    fail_clause = 'case "$*" in *"smpy host typecheck"*) exit 1 ;; esac\n' if fail_typecheck else ""
    uv_stub.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{uv_log}"\n'
        'if [ "$1" = "run" ]; then\n'
        "  shift\n"
        '  if [ "$1" = "--project" ]; then shift 2; fi\n'
        f'  if [ "$1" = "python" ]; then shift; exec "{sys.executable}" "$@"; fi\n'
        "fi\n"
        f"{fail_clause}exit 0\n",
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)


@pytest.mark.parametrize("flat", [False, True], ids=["workspace", "flat"])
def test_makefile_lint_runs_typecheck_js_only_when_tsc_exists(tmp_path: Path, flat: bool) -> None:
    """DX-02: `make lint` runs `typecheck-js` only with `tsc` and preserves existing manifests."""
    from simple_module_cli.scaffold.app_project import create_app_project

    target = tmp_path / "demo"
    create_app_project(target, name="demo", db="sqlite", tenancy=False, selected=[], flat=flat)
    stub_bin, uv_log = tmp_path / "stub_bin", tmp_path / "uv.log"
    stub_bin.mkdir()
    _write_uv_stub(stub_bin, uv_log)
    env = {
        **{k: v for k, v in os.environ.items() if k.upper() != "SM_PROJECT_ROOT"},
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "PYTHONPATH": os.pathsep.join(sys.path),
    }

    def run_lint() -> str:
        uv_log.unlink(missing_ok=True)
        res = subprocess.run(["make", "lint"], cwd=target, env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout + res.stderr
        return uv_log.read_text(encoding="utf-8")

    assert "smpy host typecheck" not in run_lint()
    client_app = target / ("client_app" if flat else "host/client_app")
    tsc = client_app / "node_modules/.bin/tsc"
    tsc.parent.mkdir(parents=True, exist_ok=True)
    tsc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    tsc.chmod(0o755)
    logged = run_lint()
    assert "smpy gen" in logged and "smpy host typecheck" in logged and "gen-pages" not in logged

    manifest = client_app / "modules.manifest.json"
    generated_ts = client_app / "modules.generated.ts"
    manifest.write_text('{"modules": ["filtered"]}\n', encoding="utf-8")
    # Missing modules.generated.ts must still trigger `smpy gen`.
    partial_log = run_lint()
    assert "smpy gen" in partial_log and "smpy host typecheck" in partial_log

    # When both outputs exist, `make lint` preserves the filtered manifest without re-running gen.
    generated_ts.write_text("// generated\n", encoding="utf-8")
    kept_log = run_lint()
    assert "smpy host typecheck" in kept_log and "smpy gen" not in kept_log
    assert "gen-pages" not in kept_log
    assert manifest.read_text(encoding="utf-8") == '{"modules": ["filtered"]}\n'


@pytest.mark.parametrize("flat", [False, True], ids=["workspace", "flat"])
def test_makefile_lint_ancestor_tsc_requires_confirmed_workspace(
    tmp_path: Path, flat: bool
) -> None:
    """Only confirmed ancestor npm workspaces trigger hoisted typecheck-js (unrelated ones skip)."""
    if shutil.which("npm") is None:
        pytest.skip("npm is required for ancestor workspace resolution")
    from simple_module_cli.scaffold.app_project import create_app_project

    ancestor = tmp_path / "monorepo"
    target = ancestor / "apps/demo"
    create_app_project(target, name="demo", db="sqlite", tenancy=False, selected=[], flat=flat)
    hoisted_tsc = ancestor / "node_modules/.bin/tsc"
    hoisted_tsc.parent.mkdir(parents=True)
    hoisted_tsc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    hoisted_tsc.chmod(0o755)
    # 1. Unrelated parent npm project (no workspace entry for this scaffold) -> skip typecheck-js.
    (ancestor / "package.json").write_text('{"private": true}\n', encoding="utf-8")

    stub_bin, uv_log = tmp_path / "stub_bin", tmp_path / "uv.log"
    stub_bin.mkdir()
    _write_uv_stub(stub_bin, uv_log, fail_typecheck=True)
    env = {
        **{k: v for k, v in os.environ.items() if k.upper() != "SM_PROJECT_ROOT"},
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    res = subprocess.run(["make", "lint"], cwd=target, env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "smpy host typecheck" not in uv_log.read_text(encoding="utf-8")

    # 2. Unrelated tsc at the scaffold root itself (non-member) also skips typecheck-js.
    root_tsc = target / "node_modules/.bin/tsc"
    root_tsc.parent.mkdir(parents=True, exist_ok=True)
    root_tsc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    root_tsc.chmod(0o755)
    if not flat:
        (target / "package.json").write_text(
            '{"private": true, "workspaces": ["packages/*"]}\n', encoding="utf-8"
        )
    uv_log.unlink(missing_ok=True)
    res_root = subprocess.run(["make", "lint"], cwd=target, env=env, capture_output=True, text=True)
    assert res_root.returncode == 0, res_root.stdout + res_root.stderr
    assert "smpy host typecheck" not in uv_log.read_text(encoding="utf-8")
    root_tsc.unlink()

    # 3. Confirmed ancestor workspace member -> runs typecheck-js and propagates non-zero exit.
    ws_rel = "apps/demo/client_app" if flat else "apps/demo/host/client_app"
    if not flat:
        # Remove inner scaffold's workspace declaration so the outer monorepo owns workspaces.
        (target / "package.json").write_text('{"private": true}\n', encoding="utf-8")
    (ancestor / "package.json").write_text(
        json.dumps({"private": True, "workspaces": [ws_rel]}), encoding="utf-8"
    )
    uv_log.unlink(missing_ok=True)
    res_ws = subprocess.run(["make", "lint"], cwd=target, env=env, capture_output=True, text=True)
    assert res_ws.returncode != 0
    assert "smpy host typecheck" in uv_log.read_text(encoding="utf-8")

    # 4. Workspace probe failure (e.g., broken npm) must fail `make lint`, not skip silently.
    bad_npm = stub_bin / "npm"
    bad_npm.write_text("#!/bin/sh\necho 'npm error boom' >&2\nexit 2\n", encoding="utf-8")
    bad_npm.chmod(0o755)
    uv_log.unlink(missing_ok=True)
    res_err = subprocess.run(["make", "lint"], cwd=target, env=env, capture_output=True, text=True)
    assert res_err.returncode != 0
    assert "smpy host typecheck" not in uv_log.read_text(encoding="utf-8")


@pytest.mark.parametrize("flat", [False, True], ids=["workspace", "flat"])
def test_makefile_dev_api_adjusts_default_public_base_url_for_custom_port(
    tmp_path: Path, flat: bool
) -> None:
    from simple_module_cli.scaffold.app_project import create_app_project

    target = tmp_path / "demo"
    create_app_project(target, name="demo", db="sqlite", tenancy=False, selected=[], flat=flat)
    stub_bin, fake_pkg, out_file = (
        tmp_path / "stub_bin",
        tmp_path / "fake_pkg",
        tmp_path / "pub.txt",
    )
    stub_bin.mkdir()
    (fake_pkg / "uvicorn").mkdir(parents=True)
    (fake_pkg / "uvicorn/__init__.py").write_text("", encoding="utf-8")
    (fake_pkg / "uvicorn/__main__.py").write_text(
        "import os, pathlib\n"
        f'pathlib.Path("{out_file}").write_text(\n'
        '    os.environ.get("SM_PUBLIC_BASE_URL", "<UNSET>"), encoding="utf-8"\n'
        ")\n",
        encoding="utf-8",
    )
    uv_stub = stub_bin / "uv"
    uv_stub.write_text(
        f'#!/bin/sh\nshift 2\nexec "{sys.executable}" "$@"\n',
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)
    base_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in {"SM_PUBLIC_BASE_URL", "SM_PROJECT_ROOT"}
    }
    base_env["PATH"] = f"{stub_bin}:{base_env['PATH']}"
    base_env["PYTHONPATH"] = f"{fake_pkg}:{os.pathsep.join(sys.path)}"

    def run_dev_api(extra_env: dict[str, str] | None = None) -> str:
        out_file.unlink(missing_ok=True)
        env = {**base_env, **(extra_env or {})}
        res = subprocess.run(
            ["make", "dev-api", "API_PORT=8201"],
            cwd=target,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        return out_file.read_text(encoding="utf-8")

    # 1. Scaffold default in .env is rewritten for custom API_PORT.
    assert run_dev_api() == "http://localhost:8201"

    # 2. Duplicate .env entries where the final assignment is custom must not be overridden.
    (target / ".env").write_text(
        "SM_PUBLIC_BASE_URL=http://localhost:8000\nSM_PUBLIC_BASE_URL=https://custom.example\n",
        encoding="utf-8",
    )
    assert run_dev_api() == "<UNSET>"

    # 3. Explicitly empty or mixed-case shell overrides win over the .env scaffold default.
    (target / ".env").write_text("SM_PUBLIC_BASE_URL=http://localhost:8000\n", encoding="utf-8")
    assert run_dev_api({"SM_PUBLIC_BASE_URL": ""}) == ""
    assert run_dev_api({"Sm_Public_Base_Url": "https://mixed.example"}) == "https://mixed.example"
