"""Resolve host ``tsconfig.json`` JSONC ``extends`` chains and effective ``paths``."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any


def strip_jsonc(raw: str) -> str:
    """Strip JSONC comments and trailing commas while leaving string literals intact."""
    out: list[str] = []
    i = 0
    n = len(raw)
    in_string = False
    while i < n:
        ch = raw[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if ch == ",":
            j = i + 1
            while j < n:
                if raw[j] in " \t\r\n":
                    j += 1
                elif raw[j : j + 2] == "//":
                    j += 2
                    while j < n and raw[j] not in "\r\n":
                        j += 1
                elif raw[j : j + 2] == "/*":
                    j += 2
                    while j + 1 < n and raw[j : j + 2] != "*/":
                        j += 1
                    j += 2
                else:
                    break
            if j < n and raw[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _read_jsonc(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(strip_jsonc(path.read_text(encoding="utf-8-sig")))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _resolve_package_tsconfig(pkg_dir: Path) -> Path | None:
    pkg_json = _read_jsonc(pkg_dir / "package.json")
    if pkg_json is not None:
        tsconfig_field = pkg_json.get("tsconfig")
        if isinstance(tsconfig_field, str) and tsconfig_field:
            target = (pkg_dir / tsconfig_field).resolve()
            if target.is_file():
                return target
    default = pkg_dir / "tsconfig.json"
    return default if default.is_file() else None


def _resolve_extends_path(base_dir: Path, spec: str) -> Path | None:
    is_path = spec.startswith((".", "/")) or bool(re.match(r"^[A-Za-z]:[\\/]", spec))
    candidates: list[Path] = []
    if is_path:
        candidates.append((base_dir / spec).resolve())
    else:
        for parent in (base_dir, *base_dir.parents):
            nm = parent / "node_modules" / spec
            if nm.exists() or nm.with_suffix(".json").exists():
                candidates.append(nm.resolve())
                break
    for candidate in candidates:
        if candidate.is_file():
            return candidate
        if not candidate.suffix and candidate.with_suffix(".json").is_file():
            return candidate.with_suffix(".json")
        if candidate.is_dir():
            resolved = _resolve_package_tsconfig(candidate)
            if resolved is not None:
                return resolved
    return None


def _extends_list(data: dict[str, Any]) -> list[str]:
    extends = data.get("extends")
    if isinstance(extends, str):
        return [extends]
    if isinstance(extends, list):
        return [item for item in extends if isinstance(item, str)]
    return []


def host_tsconfig_chain(output_dir: Path) -> list[Path]:
    """Return the host ``tsconfig.json`` and all local/installed ``extends`` ancestors."""
    chain: list[Path] = []
    seen: set[Path] = set()

    def _walk(path: Path) -> None:
        resolved = path.resolve()
        if resolved in seen or not resolved.is_file():
            return
        seen.add(resolved)
        chain.append(resolved)
        data = _read_jsonc(resolved)
        if not data:
            return
        for spec in _extends_list(data):
            parent = _resolve_extends_path(resolved.parent, spec)
            if parent is not None:
                _walk(parent)

    _walk(output_dir / "tsconfig.json")
    return chain


_RawResult = tuple[dict[str, Any] | None, Path | None, Path | None]


def _collect_raw_paths(
    tsconfig_path: Path, active: set[Path], memo: dict[Path, _RawResult]
) -> _RawResult:
    """Return ``(raw_paths, declaring_dir, effective_base_url)`` with TS precedence."""
    resolved = tsconfig_path.resolve()
    if resolved in memo:
        return memo[resolved]
    if resolved in active:
        return None, None, None
    active.add(resolved)
    try:
        data = _read_jsonc(resolved)
        if data is None:
            result: _RawResult = (None, None, None)
            memo[resolved] = result
            return result

        raw_paths: dict[str, Any] | None = None
        declaring_dir: Path | None = None
        effective_base_url: Path | None = None
        for spec in _extends_list(data):
            parent = _resolve_extends_path(resolved.parent, spec)
            if parent is None:
                continue
            p_paths, p_dir, p_base = _collect_raw_paths(parent, active, memo)
            if p_base is not None:
                effective_base_url = p_base
            if p_paths is not None:
                raw_paths, declaring_dir = p_paths, p_dir

        compiler = data.get("compilerOptions")
        if isinstance(compiler, dict):
            base_url = compiler.get("baseUrl")
            if isinstance(base_url, str) and base_url:
                effective_base_url = Path(os.path.normpath(resolved.parent / base_url))
            own_paths = compiler.get("paths")
            if isinstance(own_paths, dict):
                raw_paths, declaring_dir = own_paths, resolved.parent
        result = (raw_paths, declaring_dir, effective_base_url)
        memo[resolved] = result
        return result
    finally:
        active.discard(resolved)


def _rebase_lexical(anchor: Path, target: str) -> str:
    if Path(target).is_absolute():
        return target
    return os.path.normpath(anchor / target).replace("\\", "/")


def effective_tsconfig_paths(tsconfig_path: Path) -> tuple[dict[str, list[str]], bool]:
    """Return rebased effective ``paths`` and whether ``#host/*`` is already configured."""
    raw_paths, declaring_dir, effective_base_url = _collect_raw_paths(tsconfig_path, set(), {})
    if raw_paths is None:
        return {}, False
    anchor = effective_base_url or declaring_dir or tsconfig_path.resolve().parent
    rebased: dict[str, list[str]] = {}
    for key, targets in raw_paths.items():
        if isinstance(key, str) and isinstance(targets, list):
            rebased[key] = [
                _rebase_lexical(anchor, target) for target in targets if isinstance(target, str)
            ]
    return rebased, "#host/*" in rebased
