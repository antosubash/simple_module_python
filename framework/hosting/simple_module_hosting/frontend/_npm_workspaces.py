"""Helpers for inspecting npm ``workspaces`` declarations."""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path


def _read_workspaces_field(root: Path) -> tuple[bool, object]:
    """Return ``(has_workspaces, raw_workspaces_value)`` from ``root/package.json``."""
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if not isinstance(data, dict) or "workspaces" not in data:
        return False, None
    return True, data["workspaces"]


def _expand_braces(pattern: str) -> list[str]:
    """Expand npm/minimatch-style ``{a,b}`` brace expressions recursively."""
    start = pattern.find("{")
    if start == -1:
        return [pattern]
    depth = 0
    parts: list[str] = []
    part_start = start + 1
    end = -1
    for idx in range(start, len(pattern)):
        ch = pattern[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                parts.append(pattern[part_start:idx])
                end = idx
                break
        elif ch == "," and depth == 1:
            parts.append(pattern[part_start:idx])
            part_start = idx + 1
    if end == -1:
        return [pattern]
    prefix, suffix = pattern[:start], pattern[end + 1 :]
    if len(parts) == 1:
        return [
            f"{prefix}{{{inner}}}{tail}"
            for inner in _expand_braces(parts[0])
            for tail in _expand_braces(suffix)
        ]
    expanded: list[str] = []
    for part in parts:
        expanded.extend(_expand_braces(f"{prefix}{part}{suffix}"))
    return expanded


def _match_segments(pat_parts: list[str], path_parts: list[str]) -> bool:
    """Match workspace glob segments following npm dotfile/glob semantics."""
    if not pat_parts and not path_parts:
        return True
    if not pat_parts:
        return False
    if pat_parts[0] == "**":
        if _match_segments(pat_parts[1:], path_parts):
            return True
        if path_parts and not path_parts[0].startswith("."):
            return _match_segments(pat_parts, path_parts[1:])
        return False
    if not path_parts:
        return False
    if path_parts[0].startswith(".") and not pat_parts[0].startswith("."):
        return False
    return fnmatch.fnmatchcase(path_parts[0], pat_parts[0]) and _match_segments(
        pat_parts[1:], path_parts[1:]
    )


def _matches_workspace_patterns(raw: object, rel: str) -> bool:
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
        for expanded in _expand_braces(pat):
            candidate = expanded[2:] if expanded.startswith("./") else expanded
            candidate = candidate.strip("/")
            if candidate and _match_segments(candidate.split("/"), rel_parts):
                matched = not negated
    return matched


def is_workspace_member(repo_root: Path, client_app: Path) -> bool:
    """True when ``client_app`` matches a declared workspace entry in ``repo_root/package.json``."""
    has_ws, raw = _read_workspaces_field(repo_root)
    if not has_ws:
        return False
    try:
        rel = client_app.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return False
    return _matches_workspace_patterns(raw, rel)


def resolve_npm_install_context(repo_root: Path, client_app: Path) -> tuple[Path, list[str]]:
    """Return ``(cwd, npm_workspace_args)`` for running ``npm install`` for ``client_app``."""
    resolved_client = client_app.resolve()
    resolved_root = repo_root.resolve()
    has_ws, raw = _read_workspaces_field(resolved_root)
    if not has_ws:
        return resolved_client, []
    try:
        rel = resolved_client.relative_to(resolved_root).as_posix()
    except ValueError:
        return resolved_client, ["--workspaces=false"]
    if _matches_workspace_patterns(raw, rel):
        return resolved_root, ["--workspace", rel]
    return resolved_client, ["--workspaces=false"]
