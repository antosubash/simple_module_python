"""Tests for ``SM_PUBLIC_BASE_URL`` handling in ``smpy dev``."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def _isolate_environ() -> Iterator[None]:
    with patch.dict(os.environ):
        yield


def _setup_dev_stubs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, layout: str) -> list[dict]:
    from simple_module_cli.commands import dev_cmd

    client = tmp_path / ("host/client_app" if layout == "workspace" else "client_app")
    client.mkdir(parents=True)
    if layout == "workspace":
        (tmp_path / "host/main.py").write_text("app = None")
    else:
        (tmp_path / "main.py").write_text("app = None")
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(dev_cmd, "choose_vite_port", lambda *a, **kw: 5207)
    monkeypatch.setattr(dev_cmd, "check_port", lambda _: None)
    monkeypatch.setattr(dev_cmd.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(dev_cmd, "run_generation", lambda _root: None)
    monkeypatch.setattr(dev_cmd.os, "killpg", lambda *_a: None)
    envs: list[dict] = []
    monkeypatch.setattr(
        dev_cmd.subprocess,
        "Popen",
        lambda _cmd, **kw: (
            envs.append(kw["env"]) or SimpleNamespace(pid=1, poll=lambda: 0, wait=lambda timeout: 0)
        ),
    )
    return envs


@pytest.mark.parametrize("layout", ["workspace", "flat"])
def test_dev_rewrites_scaffold_default_public_base_url_for_custom_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    from simple_module_cli.commands import dev_cmd

    (tmp_path / ".env").write_text("SM_PUBLIC_BASE_URL=http://localhost:8000\n")
    monkeypatch.delenv("SM_PUBLIC_BASE_URL", raising=False)
    envs = _setup_dev_stubs(tmp_path, monkeypatch, layout=layout)

    assert dev_cmd.run_dev(tmp_path, port=8201) == 0
    assert envs[0]["SM_PUBLIC_BASE_URL"] == "http://localhost:8201"


def test_dev_preserves_explicit_custom_public_base_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_cli.commands import dev_cmd

    (tmp_path / ".env").write_text("SM_PUBLIC_BASE_URL=https://custom.example\n")
    monkeypatch.delenv("SM_PUBLIC_BASE_URL", raising=False)
    envs = _setup_dev_stubs(tmp_path, monkeypatch, layout="workspace")

    assert dev_cmd.run_dev(tmp_path, port=8201) == 0
    assert envs[0]["SM_PUBLIC_BASE_URL"] == "https://custom.example"


def test_dev_preserves_explicit_shell_public_base_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_cli.commands import dev_cmd

    (tmp_path / ".env").write_text("SM_PUBLIC_BASE_URL=http://localhost:8000\n")
    monkeypatch.setenv("SM_PUBLIC_BASE_URL", "http://localhost:8000")
    envs = _setup_dev_stubs(tmp_path, monkeypatch, layout="flat")

    assert dev_cmd.run_dev(tmp_path, port=8201) == 0
    assert envs[0]["SM_PUBLIC_BASE_URL"] == "http://localhost:8000"


def test_dev_preserves_lowercase_shell_public_base_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_cli.commands import dev_cmd

    (tmp_path / ".env").write_text("SM_PUBLIC_BASE_URL=http://localhost:8000\n")
    monkeypatch.delenv("SM_PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("sm_public_base_url", "https://custom.example")
    envs = _setup_dev_stubs(tmp_path, monkeypatch, layout="workspace")

    assert dev_cmd.run_dev(tmp_path, port=8201) == 0
    assert envs[0]["SM_PUBLIC_BASE_URL"] == "https://custom.example"


@pytest.mark.parametrize(
    ("var_name", "var_value"),
    [
        ("SM_PUBLIC_BASE_URL", ""),
        ("Sm_Public_Base_Url", "https://mixed.example"),
    ],
)
def test_dev_preserves_empty_and_mixed_case_shell_public_base_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, var_name: str, var_value: str
) -> None:
    from simple_module_cli.commands import dev_cmd

    (tmp_path / ".env").write_text("SM_PUBLIC_BASE_URL=http://localhost:8000\n")
    monkeypatch.delenv("SM_PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv(var_name, var_value)
    envs = _setup_dev_stubs(tmp_path, monkeypatch, layout="flat")

    assert dev_cmd.run_dev(tmp_path, port=8201) == 0
    assert envs[0]["SM_PUBLIC_BASE_URL"] == var_value


def test_exec_dev_api_respects_sm_project_root_over_cwd_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_cli.commands import dev_cmd

    cwd_dir = tmp_path / "cwd"
    project_dir = tmp_path / "project"
    (cwd_dir / "host").mkdir(parents=True)
    project_dir.mkdir(parents=True)
    (cwd_dir / ".env").write_text("SM_PUBLIC_BASE_URL=http://localhost:8000\n", encoding="utf-8")
    (project_dir / ".env").write_text(
        "SM_PUBLIC_BASE_URL=https://prod-like.example\n", encoding="utf-8"
    )
    monkeypatch.chdir(cwd_dir)
    monkeypatch.delenv("SM_PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(project_dir))
    captured: list[tuple[Path, dict[str, str]]] = []

    def fake_exec(_exe: str, _cmd: list[str], env: dict[str, str]) -> None:
        captured.append((Path.cwd(), env))

    monkeypatch.setattr(dev_cmd.os, "execvpe", fake_exec)
    monkeypatch.setattr(
        dev_cmd.subprocess, "call", lambda cmd, env: captured.append((Path.cwd(), env)) or 0
    )

    dev_cmd.exec_dev_api(chdir="host", argv=["--port", "8201"])
    assert len(captured) == 1
    assert captured[0][0] == (cwd_dir / "host").resolve()
    assert "SM_PUBLIC_BASE_URL" not in captured[0][1]

    # Relative SM_PROJECT_ROOT='.' is normalized to absolute before chdir('host') so Uvicorn
    # reads the same workspace root `.env` that apply_dev_public_base_url inspected.
    captured.clear()
    monkeypatch.chdir(cwd_dir)
    (cwd_dir / "host/.env").write_text(
        "SM_PUBLIC_BASE_URL=https://wrong-host-dir.example\n", encoding="utf-8"
    )
    monkeypatch.setenv("SM_PROJECT_ROOT", ".")
    dev_cmd.exec_dev_api(chdir="host", argv=["--port", "8201"])
    assert len(captured) == 1
    assert captured[0][0] == (cwd_dir / "host").resolve()
    assert captured[0][1]["SM_PROJECT_ROOT"] == str(cwd_dir.resolve())
    assert captured[0][1]["SM_PUBLIC_BASE_URL"] == "http://localhost:8201"
