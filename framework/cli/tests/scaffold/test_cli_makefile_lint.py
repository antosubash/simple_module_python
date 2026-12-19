"""Tests for scaffolded Makefile `lint` and `typecheck-js` targets."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("flat", [False, True], ids=["workspace", "flat"])
def test_makefile_lint_runs_typecheck_js_only_when_tsc_exists(tmp_path: Path, flat: bool) -> None:
    """DX-02: `make lint` runs `typecheck-js` only with `tsc` and preserves existing manifests."""
    from simple_module_cli.scaffold.app_project import create_app_project

    target = tmp_path / "demo"
    create_app_project(target, name="demo", db="sqlite", tenancy=False, selected=[], flat=flat)
    stub_bin, uv_log = tmp_path / "stub_bin", tmp_path / "uv.log"
    stub_bin.mkdir()
    uv_stub = stub_bin / "uv"
    uv_stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{uv_log}"\nexit 0\n', encoding="utf-8")
    uv_stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{stub_bin}:{os.environ['PATH']}"}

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
    manifest.write_text('{"modules": ["filtered"]}\n', encoding="utf-8")
    kept_log = run_lint()
    assert "smpy host typecheck" in kept_log and "smpy gen" not in kept_log
    assert "gen-pages" not in kept_log
    assert manifest.read_text(encoding="utf-8") == '{"modules": ["filtered"]}\n'


@pytest.mark.parametrize("flat", [False, True], ids=["workspace", "flat"])
def test_makefile_dev_api_adjusts_default_public_base_url_for_custom_port(
    tmp_path: Path, flat: bool
) -> None:
    from simple_module_cli.scaffold.app_project import create_app_project

    target = tmp_path / "demo"
    create_app_project(target, name="demo", db="sqlite", tenancy=False, selected=[], flat=flat)
    stub_bin, out_file = tmp_path / "stub_bin", tmp_path / "pub.txt"
    stub_bin.mkdir()
    uv_stub = stub_bin / "uv"
    uv_stub.write_text(
        f'#!/bin/sh\nprintf "%s" "$SM_PUBLIC_BASE_URL" > "{out_file}"\nexit 0\n',
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k.upper() != "SM_PUBLIC_BASE_URL"}
    env["PATH"] = f"{stub_bin}:{env['PATH']}"

    res = subprocess.run(
        ["make", "dev-api", "API_PORT=8201"],
        cwd=target,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert out_file.read_text(encoding="utf-8") == "http://localhost:8201"

    (target / ".env").write_text("SM_PUBLIC_BASE_URL=https://custom.example\n", encoding="utf-8")
    res2 = subprocess.run(
        ["make", "dev-api", "API_PORT=8201"],
        cwd=target,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert out_file.read_text(encoding="utf-8") == ""
