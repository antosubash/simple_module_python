"""Command edge-case regression tests for CLI ``--json`` output (#1349)."""

from __future__ import annotations

import json
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config
from simple_module_cli.cli import app
from simple_module_cli.commands._json_output import REDACTED
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db.schema.migration_state import MigrationState
from typer.testing import CliRunner

runner = CliRunner()


def test_migrations_status_malformed_url_and_special_char_password(
    alembic_host, monkeypatch
) -> None:
    _, _ = alembic_host
    secret = "opaque-colonless-secret-token-value"
    monkeypatch.setenv("SM_DATABASE_URL", secret)

    result = runner.invoke(app, ["migrations", "status", "--json"])
    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["ok"] is False
    assert data["status"] == "error"
    assert data["database_dialect"] is None
    assert secret not in result.stdout
    assert secret not in result.stderr

    # Password with raw ? and # in connection error must be redacted.
    url_with_specials = "postgresql+asyncpg://svc:p?w#rd@db.internal:5432/app"
    monkeypatch.setenv("SM_DATABASE_URL", url_with_specials)

    async def _fail(database_url: str, alembic_ini: str | Path, *, script=None) -> MigrationState:
        raise OSError(f"cannot connect to {database_url}")

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _fail)
    res_err = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_err.exit_code == 1
    err_data = json.loads(res_err.stdout)
    assert "p?w#rd" not in res_err.stdout
    assert "p?w#rd" not in res_err.stderr
    assert REDACTED in err_data["error"]


def test_migrations_status_dotenv_and_revision_errors_emit_json(alembic_host, monkeypatch) -> None:
    _, _ = alembic_host

    def _bad_dotenv(*_args, **_kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    with monkeypatch.context() as m:
        m.delenv("SM_DATABASE_URL", raising=False)
        m.delenv("sm_database_url", raising=False)
        m.setattr("simple_module_core.settings.dotenv.parse_dotenv", _bad_dotenv)
        res_dotenv = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_dotenv.exit_code == 1
    dotenv_data = json.loads(res_dotenv.stdout)
    assert dotenv_data["ok"] is False
    assert dotenv_data["status"] == "error"
    assert dotenv_data["error"]

    monkeypatch.setenv("SM_DATABASE_URL", "sqlite+aiosqlite:///./test.db")

    async def _state(database_url: str, alembic_ini: str | Path, *, script=None) -> MigrationState:
        return MigrationState(
            heads=frozenset({"local"}), current=frozenset({"local"}), tables=frozenset()
        )

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _state)
    monkeypatch.setattr(
        "alembic.script.ScriptDirectory.get_revision",
        lambda self, rev_id: (_ for _ in ()).throw(RuntimeError("corrupt revision")),
    )
    res_rev = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_rev.exit_code == 1
    rev_data = json.loads(res_rev.stdout)
    assert rev_data["ok"] is False
    assert rev_data["status"] == "error"
    assert "corrupt revision" in rev_data["error"]

    # OSError during config resolution must also emit structured JSON error.
    monkeypatch.setattr(
        "simple_module_cli.migrations._status.resolve_alembic_ini",
        lambda override=None: (_ for _ in ()).throw(PermissionError("denied")),
    )
    res_perm = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_perm.exit_code == 1
    assert json.loads(res_perm.stdout)["ok"] is False


def test_migrations_status_ancestor_unknown_stale_and_scrubbed_ids(
    alembic_host, monkeypatch
) -> None:
    _, versions = alembic_host
    (versions / "0002_child.py").write_text(
        '"""child rev"""\nrevision = "child"\ndown_revision = "local"\n'
        "branch_labels = None\ndepends_on = None\ndef upgrade(): pass\ndef downgrade(): pass\n",
        encoding="utf-8",
    )
    (versions / "0003_billing.py").write_text(
        '"""billing init"""\nrevision = "billing_head"\ndown_revision = None\n'
        'branch_labels = ("billing",)\ndepends_on = None\n'
        "def upgrade(): pass\ndef downgrade(): pass\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SM_DATABASE_URL", "sqlite+aiosqlite:///./test.db")

    async def _mixed(database_url: str, alembic_ini: str | Path, *, script=None) -> MigrationState:
        return MigrationState(
            heads=frozenset({"child", "billing_head"}),
            current=frozenset({"billing_head", "local"}),
            tables=frozenset(),
        )

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _mixed)
    res_json = runner.invoke(app, ["migrations", "status", "--json"])
    data = json.loads(res_json.stdout)
    assert data["status"] == "behind"
    assert data["pending_heads"] == ["child"]
    assert data["unknown_current"] == []

    res_human = runner.invoke(app, ["migrations", "status"])
    assert "Heads: 2 (1 applied, 1 pending)" in res_human.stdout
    assert "[ancestor] local" in res_human.stdout

    # All heads applied plus stale ancestor row -> diverged
    async def _stale(database_url: str, alembic_ini: str | Path, *, script=None) -> MigrationState:
        return MigrationState(
            heads=frozenset({"child", "billing_head"}),
            current=frozenset({"child", "billing_head", "local"}),
            tables=frozenset(),
        )

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _stale)
    assert json.loads(runner.invoke(app, ["migrations", "status", "--json"]).stdout)["status"] == (
        "diverged"
    )

    # Foreign revision containing a credential-bearing URL must be scrubbed
    async def _foreign(
        database_url: str, alembic_ini: str | Path, *, script=None
    ) -> MigrationState:
        return MigrationState(
            heads=frozenset({"child", "billing_head"}),
            current=frozenset({"postgresql://u:revsecret@db/app"}),
            tables=frozenset(),
        )

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _foreign)
    res_div = runner.invoke(app, ["migrations", "status", "--json"])
    div_data = json.loads(res_div.stdout)
    assert div_data["status"] == "diverged"
    assert "revsecret" not in res_div.stdout
    assert REDACTED in div_data["unknown_current"][0]


def test_migrations_status_depends_on_effective_heads_up_to_date(
    alembic_host, tmp_path: Path, monkeypatch
) -> None:
    root, versions = alembic_host
    ini = root / "alembic.ini"
    (root / "migrations" / "env.py").write_text(
        "from alembic import context\n"
        "from sqlalchemy import create_engine\n"
        'engine = create_engine(context.config.get_main_option("sqlalchemy.url"))\n'
        "with engine.connect() as conn:\n"
        "    context.configure(connection=conn, target_metadata=None)\n"
        "    with context.begin_transaction():\n"
        "        context.run_migrations()\n",
        encoding="utf-8",
    )
    (versions / "local.py").write_text(
        'revision = "local"\ndown_revision = None\nbranch_labels = None\n'
        "def upgrade(): pass\ndef downgrade(): pass\n",
        encoding="utf-8",
    )
    (versions / "0002_dep.py").write_text(
        '"""dependent branch"""\nrevision = "dep_head"\ndown_revision = None\n'
        'branch_labels = ("dep",)\ndepends_on = ("local",)\n'
        "def upgrade(): pass\ndef downgrade(): pass\n",
        encoding="utf-8",
    )
    db_file = tmp_path / "dep.db"
    cfg = Config(str(ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")
    alembic_command.upgrade(cfg, "heads")

    # Process env lowercase sm_database_url must beat uppercase SM_DATABASE_URL in .env.
    (root / ".env").write_text(
        f"SM_DATABASE_URL=sqlite+aiosqlite:///{tmp_path / 'empty_dotenv.db'}\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("SM_DATABASE_URL", raising=False)
    monkeypatch.setenv("sm_database_url", f"sqlite+aiosqlite:///{db_file}")
    res = runner.invoke(app, ["migrations", "status", "--json"])
    assert res.exit_code == 0
    data = json.loads(res.stdout)
    assert data["ok"] is True
    assert data["status"] == "up_to_date"
    assert data["up_to_date"] is True

    # Host boot migration_status agrees with CLI on depends_on branches.
    import asyncio

    from simple_module_hosting.boot.migrations import migration_status
    from sqlalchemy.ext.asyncio import create_async_engine

    async def _host_check() -> dict:
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
        try:
            return await migration_status(engine, ini)
        finally:
            await engine.dispose()

    host_status = asyncio.run(_host_check())
    assert host_status["is_current"] is True
    assert host_status["pending_count"] == 0


def test_module_list_strict_legacy_auth_and_malformed_metadata(monkeypatch) -> None:
    class _LegacyAuth(ModuleBase):
        _is_auth_provider = True
        meta = ModuleMeta(name="LegacyAuth", version="1.0.0", provides_auth=False)

    class _BadInactiveAuth(ModuleBase):
        meta = ModuleMeta(
            name="BadAuth",
            version="1.0.0",
            provides_auth=True,
            optional_depends_on=None,  # type: ignore[arg-type]
        )

    bad_mod = _BadInactiveAuth()
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.discover_modules",
        lambda *, strict=False: [_LegacyAuth()],
    )
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.resolve_auth_provider", lambda: "legacyauth"
    )
    res = runner.invoke(app, ["module", "list", "--json"])
    assert res.exit_code == 0
    data = json.loads(res.stdout)
    assert data["modules"][0]["active"] is True
    assert data["modules"][0]["provides_auth"] is True

    # Malformed inactive-provider metadata must return exit 1 + standard JSON error schema
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.discover_modules",
        lambda *, strict=False: [_LegacyAuth(), bad_mod],
    )
    res_meta = runner.invoke(app, ["module", "list", "--json"])
    assert res_meta.exit_code == 1
    meta_data = json.loads(res_meta.stdout)
    assert meta_data["ok"] is False
    assert meta_data["error"]

    class _BadEP:
        name = "broken"
        value = "broken:Mod"
        dist = None

        def load(self):
            raise RuntimeError("failed to connect postgresql://u:ep_secret@db/app")

    monkeypatch.undo()
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.entry_points", lambda group: [_BadEP()]
    )
    res_bad = runner.invoke(app, ["module", "list", "--json"])
    assert res_bad.exit_code == 1
    bad_data = json.loads(res_bad.stdout)
    assert bad_data["ok"] is False
    assert "ep_secret" not in res_bad.stdout
    assert "ep_secret" not in res_bad.stderr
    assert REDACTED in bad_data["error"]
