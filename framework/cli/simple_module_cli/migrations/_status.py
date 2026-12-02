"""Inspect Alembic migration status against the configured database."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any

from simple_module_cli.commands._json_output import REDACTED, scrub_text
from simple_module_cli.migrations._migration_support import NO_ALEMBIC_CONFIG, resolve_alembic_ini

_SAFE_DIALECT_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")


def _resolve_database_url() -> str:
    """Resolve ``SM_DATABASE_URL`` the same way ``simple_module_core`` does."""
    from simple_module_core.settings.dotenv import (
        absolutize_sqlite_url,
        find_env_file,
        load_dotenv_into_environ,
    )

    load_dotenv_into_environ()
    url = os.environ.get("SM_DATABASE_URL", "sqlite+aiosqlite:///./app.db")
    return absolutize_sqlite_url(url, anchor=find_env_file().parent)


def _parse_database_dialect(url: str) -> str | None:
    """Extract a validated SQLAlchemy dialect name, or ``None`` if malformed."""
    if "://" not in url:
        return None
    try:
        from sqlalchemy.engine import make_url

        backend = make_url(url).get_backend_name()
    except Exception:
        return None
    return backend if _SAFE_DIALECT_RE.fullmatch(backend) else None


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
    database_url: str | None = None,
) -> dict[str, Any]:
    if database_url:
        replacement = f"{dialect}://{REDACTED}" if dialect else REDACTED
        message = message.replace(database_url, replacement)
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
        "unknown_current": [],
        "branches": [],
        "error": scrub_text(message),
    }


def _classify_status(
    *,
    up_to_date: bool,
    current: list[str],
    pending_heads: list[str],
    extra_current: list[str],
    unknown_current: list[str],
) -> str:
    if up_to_date:
        return "up_to_date"
    if not current:
        return "uninitialized"
    if unknown_current:
        return "diverged"
    if pending_heads:
        return "behind"
    if extra_current:
        # All heads are applied, but stale ancestor rows remain in alembic_version.
        return "diverged"
    return "up_to_date"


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

    dialect: str | None = None
    database_url: str | None = None
    try:
        database_url = _resolve_database_url()
        dialect = _parse_database_dialect(database_url)
        if dialect is None:
            return 1, _error_payload("Invalid database URL configuration.", dialect=None, ini=ini)

        script = ScriptDirectory.from_config(Config(str(ini)))
        state = asyncio.run(read_migration_state(database_url, ini, script=script))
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
                "unknown_current": [],
                "branches": [],
                "error": None,
            }

        heads = sorted(state.heads)
        current = sorted(state.current)
        pending_heads = sorted(state.heads - state.current)
        extra_current = sorted(state.current - state.heads)
        if extra_current:
            known_revisions = {rev.revision for rev in script.walk_revisions()}
            unknown_current = [rev_id for rev_id in extra_current if rev_id not in known_revisions]
        else:
            unknown_current = []
        up_to_date = state.current == state.heads
        status = _classify_status(
            up_to_date=up_to_date,
            current=current,
            pending_heads=pending_heads,
            extra_current=extra_current,
            unknown_current=unknown_current,
        )

        branches: list[dict[str, Any]] = []
        for rev_id in heads:
            rev = script.get_revision(rev_id)
            branches.append(
                {
                    "revision": scrub_text(rev_id),
                    "labels": (
                        [scrub_text(label) for label in sorted(rev.branch_labels)]
                        if rev is not None
                        else []
                    ),
                    "applied": rev_id in state.current,
                    "description": scrub_text(rev.doc) if rev is not None and rev.doc else "",
                }
            )
    except Exception as exc:
        return 1, _error_payload(str(exc), dialect=dialect, ini=ini, database_url=database_url)

    return 0, {
        "ok": True,
        "status": status,
        "up_to_date": up_to_date,
        "database_dialect": dialect,
        "alembic_ini": _display_path(ini),
        "heads": [scrub_text(r) for r in heads],
        "current": [scrub_text(r) for r in current],
        "pending_heads": [scrub_text(r) for r in pending_heads],
        "extra_current": [scrub_text(r) for r in extra_current],
        "unknown_current": [scrub_text(r) for r in unknown_current],
        "branches": branches,
        "error": None,
    }


def format_migration_status_human(payload: dict[str, Any]) -> str:
    """Format a successful migration status payload for terminal output."""
    applied_heads = len(set(payload["heads"]) & set(payload["current"]))
    lines = [
        f"Status: {payload['status']}",
        f"Dialect: {payload['database_dialect']}",
        f"Config: {payload['alembic_ini']}",
        f"Heads: {len(payload['heads'])} ({applied_heads} applied, "
        f"{len(payload['pending_heads'])} pending)",
    ]
    for branch in payload["branches"]:
        state_tag = "applied" if branch["applied"] else "pending"
        labels = f" ({', '.join(branch['labels'])})" if branch["labels"] else ""
        desc = f" — {branch['description']}" if branch["description"] else ""
        lines.append(f"  [{state_tag}] {branch['revision']}{labels}{desc}")
    unknown_set = set(payload.get("unknown_current", ()))
    ancestors = [rev for rev in payload["extra_current"] if rev not in unknown_set]
    unknowns = [rev for rev in payload["extra_current"] if rev in unknown_set]
    if ancestors:
        lines.append(f"  [ancestor] {', '.join(ancestors)}")
    if unknowns:
        lines.append(f"  [unknown] {', '.join(unknowns)}")
    return "\n".join(lines)
