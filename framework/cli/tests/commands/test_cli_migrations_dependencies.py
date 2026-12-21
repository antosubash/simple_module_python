"""Regression tests for exact metadata-name dependency resolution in migrations new (#1466)."""

from __future__ import annotations

import pytest
from simple_module_cli.cli import app
from simple_module_cli.commands import migrations_cmd
from typer.testing import CliRunner


@pytest.fixture(autouse=True)
def _database_is_current(monkeypatch):
    """These hosts have no database; the "behind head" pre-flight is not under test."""
    monkeypatch.setattr(migrations_cmd, "database_behind_message", lambda ini: None)


def test_new_root_resolves_depends_on_by_exact_meta_name_when_packages_collide(
    tmp_path, monkeypatch
):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_core.modules import discovery

    host = tmp_path / "host"
    versions = host / "migrations" / "versions"
    versions.mkdir(parents=True)
    (host / "alembic.ini").write_text(
        "[alembic]\nscript_location = %(here)s/migrations\n"
        "path_separator = os\n"
        "version_locations = %(here)s/migrations/versions\n"
    )
    (versions / "acc.py").write_text(
        "revision = 'acc1'\ndown_revision = None\nbranch_labels = ('customer_accounts',)\n"
    )
    (versions / "leg.py").write_text(
        "revision = 'leg1'\ndown_revision = None\nbranch_labels = ('accounts',)\n"
    )
    (versions / "acmeb.py").write_text(
        "revision = 'ab1'\ndown_revision = None\nbranch_labels = ('acme_billing',)\n"
    )
    (versions / "bil.py").write_text(
        "revision = 'b1'\ndown_revision = None\nbranch_labels = ('billing',)\n"
    )

    class _AccountsMod(ModuleBase):
        meta = ModuleMeta(name="Accounts", route_prefix="/api/acc", view_prefix="/acc")

    class _LegacyMod(ModuleBase):
        meta = ModuleMeta(name="Legacy", route_prefix="/api/leg", view_prefix="/leg")

    class _AcmeBillingMod(ModuleBase):
        meta = ModuleMeta(name="Billing", route_prefix="/api/ab", view_prefix="/ab")

    class _OtherBillingMod(ModuleBase):
        meta = ModuleMeta(name="OtherBilling", route_prefix="/api/ob", view_prefix="/ob")

    class _OrdersMod(ModuleBase):
        meta = ModuleMeta(
            name="Orders",
            route_prefix="/api/orders",
            view_prefix="/orders",
            depends_on=("Accounts", "Billing"),
        )

    _AccountsMod.__module__ = "customer_accounts.module"
    _LegacyMod.__module__ = "accounts.module"
    _AcmeBillingMod.__module__ = "acme.billing.module"
    _OtherBillingMod.__module__ = "billing.module"
    _OrdersMod.__module__ = "orders.module"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        discovery,
        "discover_modules",
        lambda strict=False: [
            _AccountsMod(),
            _LegacyMod(),
            _AcmeBillingMod(),
            _OtherBillingMod(),
            _OrdersMod(),
        ],
    )
    recorded: list[list[str]] = []
    monkeypatch.setattr(
        migrations_cmd, "_default_exec_runner", lambda cmd, cwd: recorded.append(cmd) or 0
    )

    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code == 0, result.output
    cmd = recorded[0]
    depends = [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "--depends-on"]
    assert depends == ["acme_billing@head", "customer_accounts@head"]


def test_new_root_rejects_colliding_normalized_package_branch(tmp_path, monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_core.modules import discovery

    host = tmp_path / "host"
    versions = host / "migrations" / "versions"
    versions.mkdir(parents=True)
    (host / "alembic.ini").write_text(
        "[alembic]\nscript_location = %(here)s/migrations\n"
        "path_separator = os\n"
        "version_locations = %(here)s/migrations/versions\n"
    )
    (versions / "flat.py").write_text(
        "revision = 'flat1'\ndown_revision = None\nbranch_labels = ('acme_billing',)\n"
    )

    class _NsMod(ModuleBase):
        meta = ModuleMeta(name="Billing", route_prefix="/api/ns", view_prefix="/ns")

    class _FlatMod(ModuleBase):
        meta = ModuleMeta(name="FlatBilling", route_prefix="/api/flat", view_prefix="/flat")

    class _OrdersMod(ModuleBase):
        meta = ModuleMeta(
            name="Orders",
            route_prefix="/api/orders",
            view_prefix="/orders",
            depends_on=("Billing",),
        )

    _NsMod.__module__ = "acme.billing.module"
    _FlatMod.__module__ = "acme_billing.module"
    _OrdersMod.__module__ = "orders.module"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        discovery,
        "discover_modules",
        lambda strict=False: [_NsMod(), _FlatMod(), _OrdersMod()],
    )
    called: list[list[str]] = []
    monkeypatch.setattr(
        migrations_cmd, "_default_exec_runner", lambda cmd, cwd: called.append(cmd) or 0
    )

    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code != 0
    assert "Ambiguous migration branch label" in result.output
    assert called == []


def test_new_root_rejects_ambiguous_normalized_metadata_dependency_label(tmp_path, monkeypatch):
    from simple_module_core import ModuleBase, ModuleMeta
    from simple_module_core.modules import discovery

    host = tmp_path / "host"
    versions = host / "migrations" / "versions"
    versions.mkdir(parents=True)
    (host / "alembic.ini").write_text(
        "[alembic]\nscript_location = %(here)s/migrations\n"
        "path_separator = os\n"
        "version_locations = %(here)s/migrations/versions\n"
    )
    (versions / "sales.py").write_text(
        "revision = 's1'\ndown_revision = None\nbranch_labels = ('sales_ops',)\n"
    )

    class _SalesOpsA(ModuleBase):
        meta = ModuleMeta(name="SalesOps", route_prefix="/api/sa", view_prefix="/sa")

    class _SalesOpsB(ModuleBase):
        meta = ModuleMeta(name="sales_ops", route_prefix="/api/sb", view_prefix="/sb")

    class _OrdersMod(ModuleBase):
        meta = ModuleMeta(
            name="Orders",
            route_prefix="/api/orders",
            view_prefix="/orders",
            depends_on=("SalesOps",),
        )

    _SalesOpsA.__module__ = "pkg_a.module"
    _SalesOpsB.__module__ = "pkg_b.module"
    _OrdersMod.__module__ = "orders.module"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        discovery,
        "discover_modules",
        lambda strict=False: [_SalesOpsA(), _SalesOpsB(), _OrdersMod()],
    )
    called: list[list[str]] = []
    monkeypatch.setattr(
        migrations_cmd, "_default_exec_runner", lambda cmd, cwd: called.append(cmd) or 0
    )

    result = CliRunner().invoke(app, ["migrations", "new", "orders", "-m", "init"])
    assert result.exit_code != 0
    assert "Ambiguous migration branch label" in result.output
    assert called == []
