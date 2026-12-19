"""Helpers for inspecting npm ``workspaces`` declarations via ``npm``."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from subprocess import TimeoutExpired
from subprocess import run as _subprocess_run

from simple_module_hosting.frontend.manifest import repo_root_and_workspaces_from_client_app


def _has_workspaces_field(root: Path) -> bool:
    """Return whether ``root/package.json`` declares an npm ``workspaces`` field."""
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and "workspaces" in data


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
                "--loglevel=error",
                f"--workspace={rel}",
                "--offline",
                '--call=node -p "process.cwd()"',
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


def resolve_npm_install_context(
    client_app: Path,
    *,
    repo_root: Path | None = None,
    has_workspaces: bool | None = None,
    npm: str | None = None,
) -> tuple[Path, list[str]]:
    """Return ``(cwd, npm_workspace_args)`` for running ``npm install`` for ``client_app``."""
    resolved_client = client_app.resolve()
    if repo_root is None:
        resolved_root, detected_ws = repo_root_and_workspaces_from_client_app(resolved_client)
        resolved_root = resolved_root.resolve()
        has_ws = detected_ws if has_workspaces is None else has_workspaces
    else:
        resolved_root = repo_root.resolve()
        has_ws = _has_workspaces_field(resolved_root) if has_workspaces is None else has_workspaces
    if not has_ws:
        return resolved_client, []
    rel = _relative_workspace_path(resolved_root, resolved_client)
    if rel is not None and _check_npm_workspace_member(
        resolved_root, resolved_client, rel, npm=npm
    ):
        return resolved_root, ["--workspace", rel]
    return resolved_client, ["--workspaces=false"]
