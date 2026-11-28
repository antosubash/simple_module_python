"""Export, import, mask-validation, and diff helpers for curated ``settings`` commands."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import click

from simple_module_remote.commands.runtime import CliError
from simple_module_remote.http.errors import EXIT_NOT_FOUND
from simple_module_remote.output.reasons import os_reason

__all__ = [
    "EXPORT_VERSION",
    "SECRET_MASK",
    "compute_diff",
    "extract_export",
    "find_module",
    "load_import_file",
    "parse_setting_key",
    "print_manual_list",
    "validate_no_masks",
    "write_export_0600",
]

SECRET_MASK = "••••••••"
EXPORT_VERSION = 1


def parse_setting_key(key: str) -> tuple[str, str]:
    """Split ``<module>.<field>`` into ``(module, field)``."""
    module, sep, field = key.partition(".")
    if not sep or not module or not field or "." in field:
        raise click.UsageError(f"invalid setting key {key!r}: expected <module>.<field>")
    return module, field


def find_module(modules: list[dict[str, Any]], name: str) -> dict[str, Any]:
    """Match a module by package or case-insensitive module_name."""
    lowered = name.lower()
    for mod in modules:
        if mod.get("package") == name or str(mod.get("module_name", "")).lower() == lowered:
            return mod
    raise CliError(f"unknown settings module {name!r}", code=EXIT_NOT_FOUND)


def _is_override(field: dict[str, Any]) -> bool:
    if "source" in field:
        return field["source"] == "db"
    if "db_override" in field:
        return bool(field["db_override"])
    return True


def extract_export(
    modules: list[dict[str, Any]],
    *,
    module_filter: str | None = None,
) -> dict[str, Any]:
    """Build a non-secret overrides export document from ``GET /api/settings/modules``."""
    selected = [find_module(modules, module_filter)] if module_filter else list(modules)
    exported: dict[str, dict[str, Any]] = {}
    skipped_secrets: list[str] = []
    skipped_modules: list[str] = []

    for mod in sorted(selected, key=lambda m: str(m.get("package", ""))):
        pkg = str(mod.get("package", ""))
        if not pkg:
            continue
        if mod.get("manage_url"):
            skipped_modules.append(pkg)
            continue
        values: dict[str, Any] = {}
        for field in mod.get("fields") or ():
            fname = str(field.get("name", ""))
            if not fname:
                continue
            if field.get("is_secret"):
                if _is_override(field):
                    skipped_secrets.append(f"{pkg}.{fname}")
                continue
            if _is_override(field):
                values[fname] = field.get("value")
        if values:
            exported[pkg] = values

    return {
        "version": EXPORT_VERSION,
        "modules": exported,
        "skipped_secrets": sorted(skipped_secrets),
        "skipped_modules": sorted(skipped_modules),
    }


def write_export_0600(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write ``payload`` as JSON to ``path`` with mode ``0600``."""
    content = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".smr-settings-")
    except OSError as exc:
        raise CliError(f"cannot write {path}: {os_reason(exc)}") from None
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        tmp.replace(path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise CliError(f"cannot write {path}: {os_reason(exc)}") from None


def load_import_file(source: str) -> dict[str, Any]:
    """Read and validate an exported settings JSON file (or ``-`` for stdin)."""
    try:
        raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise CliError(f"cannot read {source}: {os_reason(exc)}") from None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CliError(f"invalid JSON in {source}: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("modules"), dict):
        raise CliError(f"{source}: expected a JSON object with a 'modules' mapping")
    for pkg, fields in data["modules"].items():
        if not isinstance(pkg, str) or not isinstance(fields, dict):
            raise CliError(f"{source}: 'modules.{pkg}' must be a JSON object")
    return data


def validate_no_masks(modules: dict[str, dict[str, Any]]) -> None:
    """Refuse any value equal to :data:`SECRET_MASK` anywhere in ``modules``."""
    for pkg, fields in sorted(modules.items()):
        for fname, value in sorted(fields.items()):
            if isinstance(value, str) and value == SECRET_MASK:
                raise CliError(
                    f"refusing to import masked secret value for {pkg}.{fname}: "
                    "remove it and set the secret manually"
                )


def compute_diff(
    from_modules: dict[str, dict[str, Any]],
    to_modules: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compare two environments' non-secret export maps."""
    rows: list[dict[str, Any]] = []
    all_pkgs = sorted(set(from_modules) | set(to_modules))
    for pkg in all_pkgs:
        left = from_modules.get(pkg) or {}
        right = to_modules.get(pkg) or {}
        for fname in sorted(set(left) | set(right)):
            in_left, in_right = fname in left, fname in right
            if in_left and not in_right:
                rows.append(
                    {"key": f"{pkg}.{fname}", "status": "removed", "from": left[fname], "to": None}
                )
            elif not in_left and in_right:
                rows.append(
                    {"key": f"{pkg}.{fname}", "status": "added", "from": None, "to": right[fname]}
                )
            elif left[fname] != right[fname]:
                rows.append(
                    {
                        "key": f"{pkg}.{fname}",
                        "status": "changed",
                        "from": left[fname],
                        "to": right[fname],
                    }
                )
    return rows


def print_manual_list(say_fn: Any, run_ctx: Any, secrets: list[str], skipped: list[str]) -> None:
    """Print the 'Set manually' reminder list for secrets and dedicated-page modules."""
    if not secrets and not skipped:
        return
    say_fn(run_ctx, "Set manually:")
    for key in sorted(set(secrets)):
        say_fn(run_ctx, f"  secret: {key}")
    for pkg in sorted(set(skipped)):
        say_fn(run_ctx, f"  module (dedicated settings page): {pkg}")
