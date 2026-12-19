"""Helpers for inspecting npm ``workspaces`` declarations via ``npm``."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from subprocess import TimeoutExpired
from subprocess import run as _subprocess_run

from simple_module_hosting.frontend.manifest import repo_root_from_client_app


def _read_workspaces_field(root: Path) -> tuple[bool, object]:
    """Return ``(has_workspaces, raw_workspaces_value)`` from ``root/package.json``."""
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if not isinstance(data, dict) or "workspaces" not in data:
        return False, None
    return True, data["workspaces"]


def _declares_workspaces(repo_root: Path) -> bool:
    """Return whether ``repo_root/package.json`` declares an npm ``workspaces`` field."""
    return _read_workspaces_field(repo_root)[0]


def _check_npm_workspace_member(
    resolved_root: Path, resolved_client: Path, rel: str, *, npm: str | None = None
) -> bool:
    """Invoke ``npm exec`` to confirm ``resolved_client`` itself is a declared workspace."""
    npm_bin = npm if npm is not None else shutil.which("npm")
    if not npm_bin:
        raise RuntimeError(
            f"npm is required on PATH to evaluate workspaces in {resolved_root / 'package.json'}"
        )
    try:
        result = _subprocess_run(
            [
                npm_bin,
                "exec",
                f"--workspace={rel}",
                "--offline",
                "--",
                "node",
                "-p",
                "process.cwd()",
            ],
            cwd=resolved_root,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except TimeoutExpired as exc:
        raise RuntimeError(f"Timed out resolving npm workspaces in {resolved_root}") from exc
    except OSError as exc:
        raise RuntimeError(
            f"Failed to invoke {npm_bin!r} to resolve npm workspaces in {resolved_root}: {exc}"
        ) from exc

    if result.returncode != 0:
        combined = f"{result.stderr}\n{result.stdout}"
        if "No workspaces found" in combined or "ENOWORKSPACES" in combined:
            return False
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise RuntimeError(f"Failed to resolve npm workspaces in {resolved_root}: {detail}")

    matched_paths = {
        Path(line.strip()).resolve() for line in result.stdout.splitlines() if line.strip()
    }
    return resolved_client in matched_paths


def _relative_workspace_path(resolved_root: Path, resolved_client: Path) -> str | None:
    try:
        rel = resolved_client.relative_to(resolved_root).as_posix()
    except ValueError:
        return None
    return None if not rel or rel == "." else rel


def _is_workspace_member(repo_root: Path, client_app: Path, *, npm: str | None = None) -> bool:
    """Return whether ``client_app`` is a declared npm workspace member of ``repo_root``."""
    resolved_root = repo_root.resolve()
    resolved_client = client_app.resolve()
    rel = _relative_workspace_path(resolved_root, resolved_client)
    if rel is None or not _declares_workspaces(resolved_root):
        return False
    return _check_npm_workspace_member(resolved_root, resolved_client, rel, npm=npm)


def resolve_npm_install_context(
    client_app: Path, *, repo_root: Path | None = None, npm: str | None = None
) -> tuple[Path, list[str]]:
    """Return ``(cwd, npm_workspace_args)`` for running ``npm install`` for ``client_app``."""
    resolved_client = client_app.resolve()
    resolved_root = (repo_root or repo_root_from_client_app(resolved_client)).resolve()
    if not _declares_workspaces(resolved_root):
        return resolved_client, []
    rel = _relative_workspace_path(resolved_root, resolved_client)
    if rel is not None and _check_npm_workspace_member(
        resolved_root, resolved_client, rel, npm=npm
    ):
        return resolved_root, ["--workspace", rel]
    return resolved_client, ["--workspaces=false"]
