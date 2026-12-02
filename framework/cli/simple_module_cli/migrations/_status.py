"""Inspect Alembic migration status against the configured database."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from simple_module_cli.commands._json_output import scrub_text
from simple_module_cli.migrations._migration_support import NO_ALEMBIC_CONFIG, resolve_alembic_ini


def _resolve_database_url() -> str:
    """Resolve ``SM_DATABASE_URL`` the same way ``simple_module_core`` does."""
    try:
        from simple_module_core.settings.dotenv import (
            absolutize_sqlite_url,
            find_env_file,
            parse_dotenv,
        )
    except ImportError:
        return os.environ.get("SM_DATABASE_URL", "sqlite+aiosqlite:///./app.db")

    for key, value in parse_dotenv().items():
        os.environ.setdefault(key, value)
    url = os.environ.get("SM_DATABASE_URL", "sqlite+aiosqlite:///./app.db")
    return absolutize_sqlite_url(url, anchor=find_env_file().parent)


def _database_dialect(url: str) -> str:
    return url.split(":", 1)[0].split("+", 1)[0]


def _display_path(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        rel = path.resolve().relative_to(Path.cwd().resolve())
        return scrub_text(str(rel))
    except ValueError:
        return scrub_text(str(path))


def _error_payload(
    message: str,
    *,
    dialect: str | None = None,
    ini: Path | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "error",
        "up_to_date": False,
        "database_dialect": dialect,
        "alembic_ini": _display_path(ini),
        "heads": [],
        "current": [],
        "pending_heads": [],
        "extra_current": [],
        "branches": [],
        "error": scrub_text(message),
    }


def collect_migration_status(config: Path | None = None) -> tuple[int, dict[str, Any]]:
    """Collect allowlisted, scrubbed migration status and exit code."""
    ini = resolve_alembic_ini(override=config)
    if ini is None:
        msg = f"Alembic config not found: {config}" if config else NO_ALEMBIC_CONFIG
        return 1, _error_payload(msg)

    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from simple_module_db.schema.migration_state import read_migration_state
    except ImportError:
        return 1, _error_payload(
            "Run this command in a host environment with Alembic and simple_module_db installed.",
            ini=ini,
        )

    database_url = _resolve_database_url()
    dialect = _database_dialect(database_url)

    try:
        script = ScriptDirectory.from_config(Config(str(ini)))
        state = asyncio.run(read_migration_state(database_url, ini))
    except Exception as exc:
        return 1, _error_payload(str(exc), dialect=dialect, ini=ini)

    if state is None:
        return 0, {
            "ok": True,
            "status": "no_revisions",
            "up_to_date": True,
            "database_dialect": dialect,
            "alembic_ini": _display_path(ini),
            "heads": [],
            "current": [],
            "pending_heads": [],
            "extra_current": [],
            "branches": [],
            "error": None,
        }

    heads = sorted(state.heads)
    current = sorted(state.current)
    pending_heads = sorted(state.heads - state.current)
    extra_current = sorted(state.current - state.heads)
    up_to_date = state.current == state.heads
    if up_to_date:
        status = "up_to_date"
    elif not state.current:
        status = "uninitialized"
    elif pending_heads:
        status = "behind"
    else:
        status = "diverged"

    branches: list[dict[str, Any]] = []
    for rev_id in heads:
        rev = script.get_revision(rev_id)
        branches.append(
            {
                "revision": rev_id,
                "labels": sorted(rev.branch_labels) if rev is not None else [],
                "applied": rev_id in state.current,
                "description": scrub_text(rev.doc) if rev is not None and rev.doc else "",
            }
        )

    return 0, {
        "ok": True,
        "status": status,
        "up_to_date": up_to_date,
        "database_dialect": dialect,
        "alembic_ini": _display_path(ini),
        "heads": heads,
        "current": current,
        "pending_heads": pending_heads,
        "extra_current": extra_current,
        "branches": branches,
        "error": None,
    }


def format_migration_status_human(payload: dict[str, Any]) -> str:
    """Format a successful migration status payload for terminal output."""
    lines = [
        f"Status: {payload['status']}",
        f"Dialect: {payload['database_dialect']}",
        f"Config: {payload['alembic_ini']}",
        f"Heads: {len(payload['heads'])} ({len(payload['current'])} applied, "
        f"{len(payload['pending_heads'])} pending)",
    ]
    for branch in payload["branches"]:
        state_tag = "applied" if branch["applied"] else "pending"
        labels = f" ({', '.join(branch['labels'])})" if branch["labels"] else ""
        desc = f" — {branch['description']}" if branch["description"] else ""
        lines.append(f"  [{state_tag}] {branch['revision']}{labels}{desc}")
    if payload["extra_current"]:
        lines.append(f"  [unknown] {', '.join(payload['extra_current'])}")
    return "\n".join(lines)
