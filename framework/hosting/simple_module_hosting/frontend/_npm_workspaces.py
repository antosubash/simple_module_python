"""Helpers for inspecting npm ``workspaces`` declarations via ``npm query``."""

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


def _normalized_raw_workspaces(raw: object) -> set[str]:
    """Normalize exact workspace path entries when ``npm`` cannot be invoked."""
    patterns_raw = raw.get("packages") if isinstance(raw, dict) else raw
    if not isinstance(patterns_raw, list):
        return set()
    normalized: set[str] = set()
    for entry in patterns_raw:
        if not isinstance(entry, str):
            continue
        pat = entry.strip()
        while pat.startswith("./"):
            pat = pat[2:]
        pat = pat.strip("/")
        if pat:
            normalized.add(pat)
    return normalized


def _is_workspace_member(repo_root: Path, client_app: Path, *, npm: str | None = None) -> bool:
    """Return whether ``client_app`` is a declared npm workspace member of ``repo_root``."""
    resolved_root = repo_root.resolve()
    resolved_client = client_app.resolve()
    try:
        rel = resolved_client.relative_to(resolved_root).as_posix()
    except ValueError:
        return False
    if not rel or rel == ".":
        return False
    has_ws, raw = _read_workspaces_field(resolved_root)
    if not has_ws:
        return False
    npm_bin = npm or shutil.which("npm")
    if npm_bin is not None:
        try:
            result = _subprocess_run(
                [npm_bin, "query", f"--workspace={rel}", ".workspace"],
                cwd=resolved_root,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            return result.returncode == 0
        except (OSError, TimeoutExpired):
            pass
    return rel in _normalized_raw_workspaces(raw)


def resolve_npm_install_context(
    client_app: Path, *, repo_root: Path | None = None, npm: str | None = None
) -> tuple[Path, list[str]]:
    """Return ``(cwd, npm_workspace_args)`` for running ``npm install`` for ``client_app``."""
    resolved_client = client_app.resolve()
    resolved_root = (repo_root or repo_root_from_client_app(resolved_client)).resolve()
    if not _declares_workspaces(resolved_root):
        return resolved_client, []
    if _is_workspace_member(resolved_root, resolved_client, npm=npm):
        rel = resolved_client.relative_to(resolved_root).as_posix()
        return resolved_root, ["--workspace", rel]
    return resolved_client, ["--workspaces=false"]
