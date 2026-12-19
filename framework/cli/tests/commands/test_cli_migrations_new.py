"""Module migrations choose a branch in flat and workspace hosts (#984)."""

import os
from os import pathsep
from pathlib import Path
from shutil import copyfile

import alembic
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from simple_module_cli.cli import app
from simple_module_cli.commands import migrations_cmd
from typer.testing import CliRunner


@pytest.mark.parametrize("label", [None, "orders"])
def test_new_selects_existing_label_or_creates_labelled_root(alembic_host, monkeypatch, label):
    host, versions = alembic_host
    if label:
        (versions / "local.py").write_text(
            "revision = 'local'\ndown_revision = None\nbranch_labels = ('orders',)\n"
        )
    calls = []
    monkeypatch.setattr(
        migrations_cmd,
        "_default_exec_runner",
        lambda cmd, cwd: calls.append((cmd, cwd)) or 0,
        raising=False,
    )
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    assert calls == [
        (
            [
                "uv",
                "run",
                "alembic",
                "-c",
                str(host / "alembic.ini"),
                "revision",
                "--autogenerate",
                "-m",
                "init",
                *(
                    ["--head", "orders@head"]
                    if label
                    else [
                        "--head",
                        "base",
                        "--branch-label",
                        "orders",
                        "--version-path",
                        str(versions),
                    ]
                ),
            ],
            host,
        )
    ]


def test_new_workspace_keeps_app_root_as_cwd(alembic_host, monkeypatch):
    root, _ = alembic_host
    host = root / "host"
    host.mkdir()
    (root / "migrations").rename(host / "migrations")
    (root / "alembic.ini").rename(host / "alembic.ini")
    calls = []
    monkeypatch.setattr(
        migrations_cmd,
        "_default_exec_runner",
        lambda cmd, cwd: calls.append((cmd, cwd)) or 0,
        raising=False,
    )
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    assert calls[0][0][:6] == ["uv", "run", "--project", str(host), "alembic", "-c"]
    assert calls[0][1] == root


def test_new_propagates_alembic_failure(alembic_host, monkeypatch):
    monkeypatch.setattr(migrations_cmd, "_default_exec_runner", lambda *a: 1, raising=False)
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 1


def test_first_root_with_multiple_version_locations_is_created_in_configured_directory(
    alembic_host, monkeypatch
):
    host, versions = alembic_host
    destination = host / "custom_versions"
    destination.mkdir()
    ini = host / "alembic.ini"
    with ini.open("a") as output:
        output.write(f"path_separator = os\nversion_locations = {destination}{pathsep}{versions}\n")
    copyfile(
        Path(alembic.__file__).parent / "templates/generic/script.py.mako",
        host / "migrations/script.py.mako",
    )

    def execute(cmd, cwd):
        # Exercise Alembic's revision placement without database autogeneration.
        command.revision(
            Config(str(ini)),
            message="init",
            head=cmd[cmd.index("--head") + 1],
            branch_label=cmd[cmd.index("--branch-label") + 1],
            version_path=cmd[cmd.index("--version-path") + 1] if "--version-path" in cmd else None,
        )
        return 0

    monkeypatch.setattr(migrations_cmd, "_default_exec_runner", execute)
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    revision = ScriptDirectory.from_config(Config(str(ini))).get_revision("orders@head")
    assert revision.down_revision is None
    assert Path(revision.path).parent == destination
    assert [path.name for path in versions.glob("*.py")] == ["local.py"]


def test_new_root_adds_depends_on_for_existing_branches_and_sets_target_env(
    alembic_host, monkeypatch
):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_core.modules import discovery

    host, versions = alembic_host
    (versions / "auth_root.py").write_text(
        "revision = 'auth1'\ndown_revision = None\nbranch_labels = ('auth',)\n"
    )
    (versions / "users_root.py").write_text(
        "revision = 'users1'\ndown_revision = None\nbranch_labels = ('users',)\n"
    )

    class _OrdersModule(ModuleBase):
        meta = ModuleMeta(
            name="Orders",
            route_prefix="/api/orders",
            view_prefix="/orders",
            depends_on=("Users", "auth", "missing_branch"),
        )

    _OrdersModule.__module__ = "orders.module"
    monkeypatch.setattr(discovery, "discover_modules", lambda strict=False: [_OrdersModule()])

    recorded: list[tuple[list[str], str | None]] = []

    def fake_runner(cmd, cwd):
        recorded.append((cmd, os.environ.get("SM_MIGRATION_TARGET_MODULE")))
        return 0

    monkeypatch.setattr(migrations_cmd, "_default_exec_runner", fake_runner)
    monkeypatch.delenv("SM_MIGRATION_TARGET_MODULE", raising=False)
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    assert "SM_MIGRATION_TARGET_MODULE" not in os.environ
    assert recorded == [
        (
            [
                "uv",
                "run",
                "alembic",
                "-c",
                str(host / "alembic.ini"),
                "revision",
                "--autogenerate",
                "-m",
                "init",
                "--head",
                "base",
                "--branch-label",
                "orders",
                "--version-path",
                str(versions),
                "--depends-on",
                "auth@head",
                "--depends-on",
                "users@head",
            ],
            "orders",
        )
    ]


def test_new_root_resolves_package_labelled_and_namespaced_dependencies(alembic_host, monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_core.modules import discovery

    _host, versions = alembic_host
    (versions / "accounts_root.py").write_text(
        "revision = 'acc1'\ndown_revision = None\nbranch_labels = ('customer_accounts',)\n"
    )

    class _AccountsModule(ModuleBase):
        meta = ModuleMeta(
            name="Accounts",
            route_prefix="/api/accounts",
            view_prefix="/accounts",
        )

    class _BillingModule(ModuleBase):
        meta = ModuleMeta(
            name="Billing",
            route_prefix="/api/billing",
            view_prefix="/billing",
            depends_on=("Accounts",),
        )

    _AccountsModule.__module__ = "customer_accounts.module"
    _BillingModule.__module__ = "acme.billing.module"
    monkeypatch.setattr(
        discovery,
        "discover_modules",
        lambda strict=False: [_AccountsModule(), _BillingModule()],
    )

    recorded: list[list[str]] = []
    monkeypatch.setattr(
        migrations_cmd, "_default_exec_runner", lambda cmd, cwd: recorded.append(cmd) or 0
    )
    result = CliRunner().invoke(app, ["migrations", "new", "acme_billing", "-m", "init"])
    assert result.exit_code == 0, result.output
    assert "--depends-on" in recorded[0]
    assert "customer_accounts@head" in recorded[0]


def test_new_root_fails_when_module_discovery_raises(alembic_host, monkeypatch):
    from types import SimpleNamespace

    from simple_module_core.modules import discovery

    broken_ep = SimpleNamespace(
        name="broken",
        value="broken.module:BrokenModule",
        dist=None,
        load=lambda: (_ for _ in ()).throw(ImportError("missing dependency")),
    )
    monkeypatch.setattr(discovery, "entry_points", lambda group=None: [broken_ep])
    called: list[list[str]] = []
    monkeypatch.setattr(
        migrations_cmd, "_default_exec_runner", lambda cmd, cwd: called.append(cmd) or 0
    )
    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code != 0
    assert "Failed to load module entry point 'broken'" in result.output
    assert called == []


def test_new_root_fails_on_ambiguous_dependency_branch_labels(alembic_host, monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_core.modules import discovery

    _host, versions = alembic_host
    (versions / "a1.py").write_text(
        "revision = 'a1'\ndown_revision = None\nbranch_labels = ('accounts',)\n"
    )
    (versions / "a2.py").write_text(
        "revision = 'a2'\ndown_revision = None\nbranch_labels = ('customer_accounts',)\n"
    )

    class _AccountsModule(ModuleBase):
        meta = ModuleMeta(name="Accounts", route_prefix="/api/accounts", view_prefix="/accounts")

    class _BillingModule(ModuleBase):
        meta = ModuleMeta(
            name="Billing",
            route_prefix="/api/billing",
            view_prefix="/billing",
            depends_on=("Accounts",),
        )

    _AccountsModule.__module__ = "customer_accounts.module"
    _BillingModule.__module__ = "billing.module"
    monkeypatch.setattr(
        discovery,
        "discover_modules",
        lambda strict=False: [_AccountsModule(), _BillingModule()],
    )
    result = CliRunner().invoke(app, ["migrations", "new", "billing", "-m", "init"])
    assert result.exit_code != 0
    assert "Ambiguous migration branch labels" in result.output
