"""Tests for ``--json`` output on inspection & diagnostic CLI commands (#1349)."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from simple_module_cli.cli import app
from simple_module_cli.commands._json_output import REDACTED, scrub_text
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core import __main__ as core_doctor
from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_db.schema.migration_state import MigrationState
from typer.testing import CliRunner

runner = CliRunner()

_DOCTOR_KEYS = {"ok", "modules_checked", "summary", "diagnostics", "error"}
_DIAG_KEYS = {"code", "level", "module", "message", "file", "suggestion"}
_MIGRATIONS_KEYS = {"ok", "status", "up_to_date", "database_dialect", "alembic_ini", "heads"} | {
    "current",
    "pending_heads",
    "extra_current",
    "unknown_current",
    "branches",
    "error",
}
_MODULE_LIST_KEYS = {"ok", "count", "active_count", "modules", "error"}
_MODULE_ITEM_KEYS = {"name", "package", "version", "active", "route_prefix", "view_prefix"} | {
    "admin_view_prefix",
    "depends_on",
    "optional_depends_on",
    "provides_auth",
    "i18n_audience",
}


class _SampleMod(ModuleBase):
    meta = ModuleMeta(
        name="Orders",
        version="1.2.3",
        route_prefix="/api/orders",
        view_prefix="/orders",
        depends_on=["Users"],
        i18n_audience="admin",
    )


class _AuthA(ModuleBase):
    meta = ModuleMeta(name="Users", version="1.0.0", provides_auth=True)


class _AuthB(ModuleBase):
    meta = ModuleMeta(name="Oidc", version="1.0.0", provides_auth=True)


def test_scrub_text_redacts_urls_and_secrets() -> None:
    raw = (
        "connect failed: postgresql+asyncpg://admin:hunter2@db.internal:5432/app "
        "and redis://:redispass@cache:6379/0 "
        "SM_DATABASE_URL=postgresql://u:p@host/db "
        "SM_REDIS_URL=redis://:secret@redis:6379/1 "
        "Authorization: Bearer tok_super_secret"
    )
    scrubbed = scrub_text(raw)
    for leaked in ("hunter2", "redispass", "u:p", "secret", "tok_super_secret"):
        assert leaked not in scrubbed
    assert f"postgresql+asyncpg://{REDACTED}@db.internal:5432/app" in scrubbed
    assert f"redis://{REDACTED}@cache:6379/0" in scrubbed


def test_doctor_json_clean_and_routes_logs_to_stderr(monkeypatch) -> None:
    logger = logging.getLogger("test.cli.json.doctor")
    handler = logging.StreamHandler(sys.__stdout__)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    def _checks() -> tuple[int, list[Diagnostic]]:
        print("noisy stdout print during doctor")
        logger.warning("noisy logger warning during doctor")
        return (
            2,
            [
                Diagnostic(
                    level=DiagnosticLevel.WARNING,
                    code="SM026",
                    message="Expression index check skipped",
                    module_name="Users",
                    suggestion="Verify on PostgreSQL",
                )
            ],
        )

    monkeypatch.setattr(core_doctor, "run_doctor_checks", _checks)
    try:
        result = runner.invoke(app, ["doctor", "--json"])
    finally:
        logger.removeHandler(handler)

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert set(data.keys()) == _DOCTOR_KEYS
    assert data["ok"] is True
    assert data["modules_checked"] == 2
    assert data["summary"] == {"errors": 0, "warnings": 1, "info": 0}
    assert len(data["diagnostics"]) == 1
    assert set(data["diagnostics"][0].keys()) == _DIAG_KEYS
    assert "noisy stdout print during doctor" in result.stderr
    assert "noisy logger warning during doctor" in result.stderr


def test_doctor_json_preserves_nonzero_exit_and_scrubs_secrets(monkeypatch) -> None:
    def _checks() -> tuple[int, list[Diagnostic]]:
        return (
            1,
            [
                Diagnostic(
                    level=DiagnosticLevel.ERROR,
                    code="SM010",
                    message="Failed against postgresql://alice:hunter2@db.internal:5432/app",
                    module_name="migrations",
                    suggestion="Check SM_DATABASE_URL=postgresql://alice:hunter2@db.internal/app",
                )
            ],
        )

    monkeypatch.setattr(core_doctor, "run_doctor_checks", _checks)
    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["ok"] is False
    assert data["summary"]["errors"] == 1
    assert "hunter2" not in result.stdout
    assert REDACTED in data["diagnostics"][0]["message"]


def test_doctor_json_scrubs_unexpected_exception(monkeypatch) -> None:
    def _boom() -> tuple[int, list[Diagnostic]]:
        raise RuntimeError("boom redis://:myredispass@redis.internal:6379/0")

    monkeypatch.setattr(core_doctor, "run_doctor_checks", _boom)
    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["ok"] is False
    assert "myredispass" not in result.stdout
    assert REDACTED in data["error"]


def test_migrations_status_json_up_to_date(alembic_host, monkeypatch) -> None:
    _, _ = alembic_host

    async def _fake_state(
        database_url: str, alembic_ini: str | Path, *, script=None
    ) -> MigrationState:
        print("noisy alembic print")
        return MigrationState(
            heads=frozenset({"local"}),
            current=frozenset({"local"}),
            tables=frozenset({"alembic_version"}),
        )

    monkeypatch.setenv("SM_DATABASE_URL", "sqlite+aiosqlite:///./test.db")
    monkeypatch.setattr(
        "simple_module_db.schema.migration_state.read_migration_state",
        _fake_state,
    )
    result = runner.invoke(app, ["migrations", "status", "--json"])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert set(data.keys()) == _MIGRATIONS_KEYS
    assert data["ok"] is True
    assert data["status"] == "up_to_date"
    assert data["up_to_date"] is True
    assert data["database_dialect"] == "sqlite"
    assert data["heads"] == ["local"]
    assert data["current"] == ["local"]
    assert data["pending_heads"] == []
    assert data["branches"][0]["revision"] == "local"
    assert data["branches"][0]["applied"] is True
    assert "noisy alembic print" in result.stderr


def test_migrations_status_json_behind_and_error_scrubbing(alembic_host, monkeypatch) -> None:
    _, _ = alembic_host

    async def _uninit(database_url: str, alembic_ini: str | Path, *, script=None) -> MigrationState:
        return MigrationState(heads=frozenset({"local"}), current=frozenset(), tables=frozenset())

    monkeypatch.setenv("SM_DATABASE_URL", "postgresql+asyncpg://svc:hunter2@db.internal:5432/app")
    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _uninit)
    res_pending = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_pending.exit_code == 0
    pending_data = json.loads(res_pending.stdout)
    assert pending_data["up_to_date"] is False
    assert pending_data["status"] == "uninitialized"
    assert pending_data["pending_heads"] == ["local"]
    assert pending_data["database_dialect"] == "postgresql"
    assert "hunter2" not in res_pending.stdout

    async def _connect_fail(
        database_url: str, alembic_ini: str | Path, *, script=None
    ) -> MigrationState:
        raise OSError(f"cannot connect to {database_url}")

    monkeypatch.setattr(
        "simple_module_db.schema.migration_state.read_migration_state",
        _connect_fail,
    )
    res_err = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_err.exit_code == 1
    err_data = json.loads(res_err.stdout)
    assert err_data["ok"] is False
    assert err_data["status"] == "error"
    assert "hunter2" not in res_err.stdout
    assert REDACTED in err_data["error"]


def test_migrations_status_json_missing_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["migrations", "status", "--json"])

    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["ok"] is False
    assert data["status"] == "error"
    assert data["alembic_ini"] is None


def test_module_list_json_allowlist_and_stderr_isolation(monkeypatch) -> None:
    mods = [_SampleMod(), _AuthA(), _AuthB()]

    def _discover(*, strict: bool = False):
        print("noisy discovery print")
        return mods

    monkeypatch.setattr("simple_module_core.modules.discovery.discover_modules", _discover)
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.resolve_auth_provider", lambda: "users"
    )
    result = runner.invoke(app, ["module", "list", "--json"])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert set(data.keys()) == _MODULE_LIST_KEYS
    assert data["ok"] is True
    assert data["count"] == 3
    assert data["active_count"] == 2
    by_name = {item["name"]: item for item in data["modules"]}
    assert set(by_name["Orders"].keys()) == _MODULE_ITEM_KEYS
    assert by_name["Orders"]["active"] is True
    assert by_name["Orders"]["depends_on"] == ["Users"]
    assert by_name["Users"]["active"] is True
    assert by_name["Oidc"]["active"] is False
    assert "noisy discovery print" in result.stderr


def test_module_list_json_scrubs_discovery_error(monkeypatch) -> None:
    def _fail(*, strict: bool = False):
        raise RuntimeError("broken module using postgresql://u:s3cr3t@db/app")

    monkeypatch.setattr("simple_module_core.modules.discovery.discover_modules", _fail)
    result = runner.invoke(app, ["module", "list", "--json"])

    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["ok"] is False
    assert "s3cr3t" not in result.stdout
    assert REDACTED in data["error"]


def test_human_mode_migrations_status_and_module_list(alembic_host, monkeypatch) -> None:
    _, _ = alembic_host

    async def _state(database_url: str, alembic_ini: str | Path, *, script=None) -> MigrationState:
        return MigrationState(
            heads=frozenset({"local"}), current=frozenset({"local"}), tables=frozenset()
        )

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _state)
    res_mig = runner.invoke(app, ["migrations", "status"])
    assert res_mig.exit_code == 0
    assert "Status: up_to_date" in res_mig.stdout
    assert "[applied] local" in res_mig.stdout

    monkeypatch.setattr(
        "simple_module_core.modules.discovery.discover_modules",
        lambda *, strict=False: [_SampleMod(), _AuthA()],
    )
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.resolve_auth_provider", lambda: "users"
    )
    res_mod = runner.invoke(app, ["module", "list"])
    assert res_mod.exit_code == 0
    assert "Orders (v1.2.3) [active]" in res_mod.stdout
