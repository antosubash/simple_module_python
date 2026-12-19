"""Tests for npm workspace resolution in ``simple_module_hosting.frontend._npm_workspaces``."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("workspaces", "extra_dirs", "rel", "expect_workspace"),
    [
        (["host/client_app", "modules/*"], [], "host/client_app", True),
        (["host/client_app", "modules/*"], [], "modules/orders", True),
        (
            ["host/client_app", "modules/*"],
            [],
            "modules/orders/.smpy/verify-host/client_app",
            False,
        ),
        (["modules/**"], [], "modules/orders/.smpy/verify-host/client_app", False),
        (["modules/**"], [], "modules/orders/client_app", True),
        (["{host,apps}/client_app"], [], "host/client_app", True),
        (["{host,apps}/client_app"], [], "other/client_app", False),
        (["@(host|apps)/client_app"], [], "host/client_app", True),
        (["packages/*", "!packages/ignored"], [], "packages/ui", True),
        (["packages/*", "!packages/ignored"], [], "packages/ignored", False),
        ({"packages": ["apps/**"]}, [], "apps/web/client_app", True),
        (["./host/client_app/"], [], "host/client_app", True),
        # Parent directory of a declared workspace must not be treated as a member itself.
        (["client_app/plugins"], ["client_app/plugins"], "client_app", False),
        (["host/client_app"], ["host/client_app"], "host", False),
        (
            ["host/client_app", "client_app/plugins"],
            ["host/client_app", "client_app/plugins"],
            "client_app",
            False,
        ),
    ],
)
def test_resolve_npm_install_context_matches_npm_patterns(
    tmp_path: Path,
    workspaces: object,
    extra_dirs: list[str],
    rel: str,
    expect_workspace: bool,
) -> None:
    from simple_module_hosting.frontend._npm_workspaces import resolve_npm_install_context

    if shutil.which("npm") is None:
        pytest.skip("npm is required for npm workspace resolution integration tests")
    (tmp_path / "package.json").write_text(json.dumps({"workspaces": workspaces}), encoding="utf-8")
    for extra in extra_dirs:
        p = tmp_path / extra
        p.mkdir(parents=True, exist_ok=True)
        (p / "package.json").write_text("{}", encoding="utf-8")
    target = tmp_path / rel
    target.mkdir(parents=True, exist_ok=True)
    (target / "package.json").write_text("{}", encoding="utf-8")
    cwd, args = resolve_npm_install_context(target, repo_root=tmp_path)
    if expect_workspace:
        assert cwd == tmp_path.resolve()
        assert args == ["--workspace", rel]
    else:
        assert cwd == target.resolve()
        assert args == ["--workspaces=false"]


def test_resolve_npm_install_context_distinguishes_non_member_from_npm_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.frontend import _npm_workspaces
    from simple_module_hosting.frontend._npm_workspaces import resolve_npm_install_context

    (tmp_path / "package.json").write_text('{"workspaces": ["host/*"]}', encoding="utf-8")
    target = tmp_path / "host/client_app"
    target.mkdir(parents=True)

    # Confirmed non-membership (ENOWORKSPACES / "No workspaces found").
    monkeypatch.setattr(
        _npm_workspaces,
        "_subprocess_run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["npm"], 1, stdout="", stderr="npm error No workspaces found:\n"
        ),
    )
    assert resolve_npm_install_context(target, repo_root=tmp_path, npm="npm") == (
        target.resolve(),
        ["--workspaces=false"],
    )

    # Unexpected npm error must surface instead of guessing.
    monkeypatch.setattr(
        _npm_workspaces,
        "_subprocess_run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["npm"], 2, stdout="", stderr="npm error EJSONPARSE\n"
        ),
    )
    with pytest.raises(RuntimeError, match="Failed to resolve npm workspaces"):
        resolve_npm_install_context(target, repo_root=tmp_path, npm="npm")

    # Timeout must surface instead of falling back.
    def _timeout(*_a: object, **_kw: object) -> object:
        raise subprocess.TimeoutExpired(cmd=["npm"], timeout=15)

    monkeypatch.setattr(_npm_workspaces, "_subprocess_run", _timeout)
    with pytest.raises(RuntimeError, match="Timed out resolving npm workspaces"):
        resolve_npm_install_context(target, repo_root=tmp_path, npm="npm")

    # Missing npm binary must surface when workspaces are declared.
    monkeypatch.setattr(_npm_workspaces.shutil, "which", lambda _n: None)
    with pytest.raises(RuntimeError, match="npm is required"):
        resolve_npm_install_context(target, repo_root=tmp_path)


def test_resolve_npm_install_context_reads_manifest_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.frontend import _npm_workspaces
    from simple_module_hosting.frontend._npm_workspaces import resolve_npm_install_context

    root_pkg = tmp_path / "package.json"
    root_pkg.write_text('{"workspaces": ["host/client_app"]}', encoding="utf-8")
    target = tmp_path / "host/client_app"
    target.mkdir(parents=True)

    reads = 0
    original_read_text = Path.read_text

    def counting_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal reads
        if self.resolve() == root_pkg.resolve():
            reads += 1
        return original_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    monkeypatch.setattr(
        _npm_workspaces,
        "_subprocess_run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["npm"], 0, stdout=f"{target.resolve()}\n", stderr=""
        ),
    )

    assert resolve_npm_install_context(target, npm="npm") == (
        tmp_path.resolve(),
        ["--workspace", "host/client_app"],
    )
    assert reads == 1


def test_resolve_npm_install_context_handles_custom_prefix_and_silent_loglevel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.frontend._npm_workspaces import resolve_npm_install_context

    if shutil.which("npm") is None:
        pytest.skip("npm is required for npm workspace resolution integration tests")
    empty_prefix = tmp_path / "empty-prefix"
    empty_prefix.mkdir()
    (tmp_path / "package.json").write_text('{"workspaces": ["host/client_app"]}', encoding="utf-8")
    member = tmp_path / "host/client_app"
    nested = tmp_path / "modules/orders/.smpy/verify-host/client_app"
    for p in (member, nested):
        p.mkdir(parents=True)
        (p / "package.json").write_text("{}", encoding="utf-8")

    monkeypatch.setenv("npm_config_prefix", str(empty_prefix))
    monkeypatch.setenv("npm_config_loglevel", "silent")
    assert resolve_npm_install_context(member) == (
        tmp_path.resolve(),
        ["--workspace", "host/client_app"],
    )
    assert resolve_npm_install_context(nested) == (
        nested.resolve(),
        ["--workspaces=false"],
    )


def test_repo_root_reads_non_workspace_immediate_parent_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from simple_module_hosting.frontend.manifest import repo_root_and_workspaces_from_client_app

    parent_pkg = tmp_path / "package.json"
    parent_pkg.write_text('{"private": true}', encoding="utf-8")
    client_app = tmp_path / "client_app"
    client_app.mkdir()

    reads = 0
    original_read_text = Path.read_text

    def counting_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal reads
        if self.resolve() == parent_pkg.resolve():
            reads += 1
        return original_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    assert repo_root_and_workspaces_from_client_app(client_app) == (tmp_path.resolve(), False)
    assert reads == 1
