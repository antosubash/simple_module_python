"""Helpers for inspecting npm ``workspaces`` declarations."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from simple_module_hosting.frontend.manifest import repo_root_from_client_app

_INT_RANGE_RE = re.compile(r"^(-?\d+)\.\.(-?\d+)$")
_CHAR_RANGE_RE = re.compile(r"^([a-zA-Z])\.\.([a-zA-Z])$")


def _read_workspaces_field(root: Path) -> tuple[bool, object]:
    """Return ``(has_workspaces, raw_workspaces_value)`` from ``root/package.json``."""
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if not isinstance(data, dict) or "workspaces" not in data:
        return False, None
    return True, data["workspaces"]


def _expand_range(expr: str) -> list[str] | None:
    if m := _INT_RANGE_RE.match(expr):
        a_str, b_str = m.groups()
        a, b = int(a_str), int(b_str)
        step = 1 if a <= b else -1
        width = (
            max(len(a_str), len(b_str)) if (a_str.startswith("0") or b_str.startswith("0")) else 0
        )
        return [str(n).zfill(width) if width else str(n) for n in range(a, b + step, step)]
    if m := _CHAR_RANGE_RE.match(expr):
        a, b = ord(m.group(1)), ord(m.group(2))
        step = 1 if a <= b else -1
        return [chr(c) for c in range(a, b + step, step)]
    return None


def _expand_braces(pattern: str) -> list[str]:
    """Expand npm/minimatch-style ``{a,b}`` and ``{a..b}`` brace expressions."""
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
        if (seq := _expand_range(parts[0])) is not None:
            return [res for item in seq for res in _expand_braces(f"{prefix}{item}{suffix}")]
        return [
            f"{prefix}{{{inner}}}{tail}"
            for inner in _expand_braces(parts[0])
            for tail in _expand_braces(suffix)
        ]
    return [res for part in parts for res in _expand_braces(f"{prefix}{part}{suffix}")]


def _find_matching_paren(pat: str, open_idx: int) -> int:
    depth = 1
    idx = open_idx + 1
    while idx < len(pat):
        ch = pat[idx]
        if ch == "\\" and idx + 1 < len(pat):
            idx += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx
        idx += 1
    return -1


def _split_top_level_pipes(body: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    idx = 0
    while idx < len(body):
        ch = body[idx]
        if ch == "\\" and idx + 1 < len(body):
            idx += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "|" and depth == 0:
            parts.append(body[start:idx])
            start = idx + 1
        idx += 1
    parts.append(body[start:])
    return parts


def _parse_char_class(pat: str, idx: int) -> tuple[str, int]:
    """Parse ``[...]`` glob character class, allowing leading ``]``."""
    pos = idx + 1
    neg = ""
    if pos < len(pat) and pat[pos] in ("!", "^"):
        neg = "^"
        pos += 1
    if pos < len(pat) and pat[pos] == "]":
        pos += 1
    end = pat.find("]", pos)
    if end == -1:
        return r"\[", idx + 1
    inner = pat[idx + 1 + (1 if neg else 0) : end]
    if inner.startswith("]"):
        inner = r"\]" + inner[1:]
    return f"[{neg}{inner}]", end + 1


def _segment_to_regex(pat: str) -> str:
    """Translate one npm/minimatch segment (including extglobs) into regex source."""
    out: list[str] = []
    idx = 0
    while idx < len(pat):
        ch = pat[idx]
        if ch == "\\" and idx + 1 < len(pat):
            out.append(re.escape(pat[idx + 1]))
            idx += 2
            continue
        if ch in "?*+@!" and idx + 1 < len(pat) and pat[idx + 1] == "(":
            close_idx = _find_matching_paren(pat, idx + 1)
            if close_idx != -1:
                sub = pat[idx + 2 : close_idx]
                alts = "|".join(_segment_to_regex(p) for p in _split_top_level_pipes(sub))
                if ch == "!":
                    tail = _segment_to_regex(pat[close_idx + 1 :])
                    out.append(f"(?!(?:{alts})(?:{tail})\\Z).*{tail}")
                    return "".join(out)
                quant = "" if ch == "@" else ch
                out.append(f"(?:{alts}){quant}")
                idx = close_idx + 1
                continue
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        elif ch == "[":
            piece, idx = _parse_char_class(pat, idx)
            out.append(piece)
            continue
        else:
            out.append(re.escape(ch))
        idx += 1
    return "".join(out)


@lru_cache(maxsize=256)
def _compile_segment(pat: str) -> re.Pattern[str] | None:
    try:
        return re.compile(f"\\A{_segment_to_regex(pat)}\\Z", re.DOTALL)
    except re.error:
        return None


def _match_segments(pat_parts: list[str], path_parts: list[str]) -> bool:
    """Match workspace glob segments following npm dotfile/glob/extglob semantics."""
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
    compiled = _compile_segment(pat_parts[0])
    if compiled is None or not compiled.match(path_parts[0]):
        return False
    return _match_segments(pat_parts[1:], path_parts[1:])


def _matches_pattern(pattern: str, rel_parts: list[str]) -> bool:
    for expanded in _expand_braces(pattern):
        candidate = expanded.strip("/")
        if candidate and _match_segments(candidate.split("/"), rel_parts):
            return True
    return False


def _matches_workspace_patterns(raw: object, rel: str) -> bool:
    """Evaluate ``@npmcli/map-workspaces`` positive/negated workspace patterns."""
    patterns_raw = raw.get("packages") if isinstance(raw, dict) else raw
    if not rel or rel == "." or not isinstance(patterns_raw, list):
        return False
    positive: list[str] = []
    negated: list[str] = []
    for entry in patterns_raw:
        if not isinstance(entry, str) or not entry.strip():
            continue
        pat = entry.strip()
        excl_len = len(pat) - len(pat.lstrip("!"))
        pat = pat[excl_len:].lstrip("/")
        if pat.startswith("./"):
            pat = pat[2:]
        pat = pat.strip("/")
        if not pat:
            continue
        if excl_len % 2 == 1:
            negated.append(pat)
        else:
            pat_parts = pat.split("/")
            negated = [n for n in negated if not _matches_pattern(n, pat_parts)]
            positive.append(pat)
    positive = [p for p in positive if not any(_matches_pattern(n, p.split("/")) for n in negated)]
    rel_parts = rel.split("/")
    return any(_matches_pattern(p, rel_parts) for p in positive) and not any(
        _matches_pattern(n, rel_parts) for n in negated
    )


def resolve_npm_install_context(
    client_app: Path, *, repo_root: Path | None = None
) -> tuple[Path, list[str]]:
    """Return ``(cwd, npm_workspace_args)`` for running ``npm install`` for ``client_app``."""
    resolved_client = client_app.resolve()
    resolved_root = (repo_root or repo_root_from_client_app(resolved_client)).resolve()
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
