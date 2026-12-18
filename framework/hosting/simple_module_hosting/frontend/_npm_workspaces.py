"""Helpers for inspecting npm ``workspaces`` declarations."""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path


def declares_workspaces(root: Path) -> bool:
    """True when ``root/package.json`` is an npm workspace root."""
    try:
        return "workspaces" in json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False


def _match_segments(pat_parts: list[str], path_parts: list[str]) -> bool:
    """Match workspace glob segments without letting ``*`` cross path separators."""
    if not pat_parts and not path_parts:
        return True
    if not pat_parts:
        return False
    if pat_parts[0] == "**":
        return _match_segments(pat_parts[1:], path_parts) or (
            bool(path_parts) and _match_segments(pat_parts, path_parts[1:])
        )
    if not path_parts:
        return False
    return fnmatch.fnmatchcase(path_parts[0], pat_parts[0]) and _match_segments(
        pat_parts[1:], path_parts[1:]
    )


def is_workspace_member(repo_root: Path, client_app: Path) -> bool:
    """True when ``client_app`` matches a declared workspace entry in ``repo_root/package.json``."""
    try:
        rel = client_app.resolve().relative_to(repo_root.resolve()).as_posix()
        raw = json.loads((repo_root / "package.json").read_text(encoding="utf-8")).get("workspaces")
    except (ValueError, OSError, json.JSONDecodeError):
        return False
    patterns = raw.get("packages") if isinstance(raw, dict) else raw
    if not rel or rel == "." or not isinstance(patterns, list):
        return False
    rel_parts = rel.split("/")
    matched = False
    for entry in patterns:
        if not isinstance(entry, str) or not entry.strip():
            continue
        pat = entry.strip()
        negated = pat.startswith("!")
        pat = pat[1:].strip() if negated else pat
        if pat.startswith("./"):
            pat = pat[2:]
        pat = pat.strip("/")
        if pat and _match_segments(pat.split("/"), rel_parts):
            matched = not negated
    return matched
