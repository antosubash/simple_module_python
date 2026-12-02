"""Edge-case and security regression tests for CLI ``--json`` output (#1349)."""

from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

from simple_module_cli.cli import app
from simple_module_cli.commands._json_output import MAX_TEXT, REDACTED, TRUNCATED, scrub_text
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_db.schema.migration_state import MigrationState
from typer.testing import CliRunner

runner = CliRunner()


def test_scrub_text_handles_escaped_quotes_long_values_and_encoded_query_keys() -> None:
    escaped = 'password="foo\\"bar_secret" next=ok'
    scrubbed_escaped = scrub_text(escaped)
    assert "bar_secret" not in scrubbed_escaped
    assert scrubbed_escaped == 'password="[Filtered]" next=ok'

    long_val = "x" * 5000 + "TAIL_SECRET"
    scrubbed_long = scrub_text(f'api_key="{long_val}"')
    assert "TAIL_SECRET" not in scrubbed_long
    assert REDACTED in scrubbed_long

    long_userinfo = f"postgresql://user:{'p' * 300}END_SECRET@db.internal:5432/app"
    scrubbed_url = scrub_text(long_userinfo)
    assert "END_SECRET" not in scrubbed_url
    assert f"postgresql://{REDACTED}@db.internal:5432/app" == scrubbed_url

    encoded_query = "https://example.test/cb?%70assword=my_secret&%63ode=auth999&page=2"
    scrubbed_query = scrub_text(encoded_query)
    assert "my_secret" not in scrubbed_query
    assert "auth999" not in scrubbed_query
    assert f"%70assword={REDACTED}" in scrubbed_query
    assert f"%63ode={REDACTED}" in scrubbed_query
    assert "page=2" in scrubbed_query


def test_scrub_text_truncation_never_exposes_url_credentials() -> None:
    url = "https://alice:demo-pass@db.internal/app"
    for offset in (-10, 0, 10):
        pad_len = MAX_TEXT - len("https://alice:demo-pass") + offset
        raw = ("a" * pad_len) + " " + url
        scrubbed = scrub_text(raw)
        assert "demo-pass" not in scrubbed
        assert scrubbed.endswith(TRUNCATED)

    huge = ("a" * (MAX_TEXT * 4 - 10)) + " https://alice:huge-pass@db.internal/app"
    scrubbed_huge = scrub_text(huge)
    assert "huge-pass" not in scrubbed_huge
    assert scrubbed_huge.endswith(TRUNCATED)


def test_migrations_status_malformed_url_does_not_leak_secret(alembic_host, monkeypatch) -> None:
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


def test_migrations_status_dotenv_and_revision_errors_emit_json(alembic_host, monkeypatch) -> None:
    _, _ = alembic_host

    def _bad_dotenv(*_args, **_kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr("simple_module_core.settings.dotenv.parse_dotenv", _bad_dotenv)
    res_dotenv = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_dotenv.exit_code == 1
    dotenv_data = json.loads(res_dotenv.stdout)
    assert dotenv_data["ok"] is False
    assert dotenv_data["status"] == "error"
    assert dotenv_data["error"]

    monkeypatch.undo()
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


def test_migrations_status_ancestor_unknown_and_mixed_branches(alembic_host, monkeypatch) -> None:
    _, versions = alembic_host
    # Create a child revision on top of 'local' plus a second branch 'billing'.
    (versions / "0002_child.py").write_text(
        '"""child rev"""\n'
        'revision = "child"\n'
        'down_revision = "local"\n'
        "branch_labels = None\n"
        "depends_on = None\n"
        "def upgrade(): pass\n"
        "def downgrade(): pass\n",
        encoding="utf-8",
    )
    (versions / "0003_billing.py").write_text(
        '"""billing init"""\n'
        'revision = "billing_head"\n'
        "down_revision = None\n"
        'branch_labels = ("billing",)\n'
        "depends_on = None\n"
        "def upgrade(): pass\n"
        "def downgrade(): pass\n",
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
    assert res_json.exit_code == 0
    data = json.loads(res_json.stdout)
    assert data["status"] == "behind"
    assert data["pending_heads"] == ["child"]
    assert data["extra_current"] == ["local"]
    assert data["unknown_current"] == []

    res_human = runner.invoke(app, ["migrations", "status"])
    assert res_human.exit_code == 0
    assert "Heads: 2 (1 applied, 1 pending)" in res_human.stdout
    assert "[ancestor] local" in res_human.stdout
    assert "[unknown]" not in res_human.stdout

    async def _foreign(
        database_url: str, alembic_ini: str | Path, *, script=None
    ) -> MigrationState:
        return MigrationState(
            heads=frozenset({"child", "billing_head"}),
            current=frozenset({"foreign_rev"}),
            tables=frozenset(),
        )

    monkeypatch.setattr("simple_module_db.schema.migration_state.read_migration_state", _foreign)
    res_div = runner.invoke(app, ["migrations", "status", "--json"])
    assert res_div.exit_code == 0
    div_data = json.loads(res_div.stdout)
    assert div_data["status"] == "diverged"
    assert div_data["unknown_current"] == ["foreign_rev"]

    res_div_human = runner.invoke(app, ["migrations", "status"])
    assert "Heads: 2 (0 applied, 2 pending)" in res_div_human.stdout
    assert "[unknown] foreign_rev" in res_div_human.stdout


def test_doctor_import_isolation_and_human_compat(monkeypatch) -> None:
    fake_mod = types.ModuleType("simple_module_core.__main__")
    fake_mod.main = lambda: 0  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "simple_module_core.__main__", fake_mod)
    res_human = runner.invoke(app, ["doctor"])
    assert res_human.exit_code == 0

    class _ExplodingModule(types.ModuleType):
        def __getattr__(self, name: str):
            print("noisy import stdout postgresql://u:leakpass@db/app")
            raise RuntimeError("import boom postgresql://u:leakpass@db/app")

    monkeypatch.setitem(
        sys.modules, "simple_module_core.__main__", _ExplodingModule("simple_module_core.__main__")
    )
    res_json = runner.invoke(app, ["doctor", "--json"])
    assert res_json.exit_code == 1
    data = json.loads(res_json.stdout)
    assert data["ok"] is False
    assert "leakpass" not in res_json.stdout
    assert "leakpass" not in res_json.stderr
    assert REDACTED in data["error"]


def test_module_list_strict_discovery_and_legacy_auth_provider(monkeypatch) -> None:
    class _LegacyAuth(ModuleBase):
        _is_auth_provider = True
        meta = ModuleMeta(name="LegacyAuth", version="1.0.0", provides_auth=False)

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

    # Real entry-point failure with strict discovery must fail with ok=False and scrubbed output.
    class _BadEP:
        name = "broken"
        value = "broken:Mod"
        dist = None

        def load(self):
            raise RuntimeError("failed to connect postgresql://u:ep_secret@db/app")

    monkeypatch.undo()
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.entry_points",
        lambda group: [_BadEP()],
    )
    res_bad = runner.invoke(app, ["module", "list", "--json"])
    assert res_bad.exit_code == 1
    bad_data = json.loads(res_bad.stdout)
    assert bad_data["ok"] is False
    assert "ep_secret" not in res_bad.stdout
    assert "ep_secret" not in res_bad.stderr
    assert REDACTED in bad_data["error"]


def test_subprocess_fd1_and_noisy_plugin_isolated_from_json_stdout() -> None:
    script = (
        "import os, sys, typer\n"
        "from importlib.metadata import EntryPoint\n"
        "import simple_module_cli.commands.plugins as plugins_mod\n"
        "class _NoisyPlugin:\n"
        "    name = 'noisy'\n"
        "    value = 'noisy:app'\n"
        "    def load(self):\n"
        "        print('plugin stdout noise')\n"
        "        os.write(1, b'plugin fd1 noise\\n')\n"
        "        return typer.Typer()\n"
        "plugins_mod._iter_plugin_entries = lambda: iter([_NoisyPlugin()])\n"
        "import simple_module_core.__main__ as core_doctor\n"
        "def _checks():\n"
        "    os.write(1, b'doctor direct fd1 noise\\n')\n"
        "    print('doctor print postgresql://u:fd1secret@db/app')\n"
        "    return 1, []\n"
        "core_doctor.run_doctor_checks = _checks\n"
        "from simple_module_cli.cli import main\n"
        "sys.argv = ['smpy', 'doctor', '--json']\n"
        "main()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["modules_checked"] == 1
    assert "plugin fd1 noise" in proc.stderr
    assert "doctor direct fd1 noise" in proc.stderr
    assert "fd1secret" not in proc.stdout
    assert "fd1secret" not in proc.stderr
