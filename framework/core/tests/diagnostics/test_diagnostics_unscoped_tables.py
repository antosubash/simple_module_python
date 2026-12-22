"""SM038 — a multi-tenant app's own tables must be tenant-scoped (or opt out)."""

from __future__ import annotations

import sys
import types
from itertools import count

import pytest
from simple_module_core.diagnostics import DiagnosticLevel, run_diagnostics
from simple_module_core.diagnostics._tenant_scope import (
    check_unscoped_tables,
    is_app_package,
    is_framework_package,
    is_local_package,
)
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table

_ids = count()


class MultiTenantMixin:  # stands in for simple_module_db's, matched by name
    pass


def _model(pkg: str, table: str, *columns: Column, bases=(), **attrs):
    cols = [Column("id", Integer, primary_key=True), *columns]
    ns = {"__table__": Table(table, MetaData(), *cols), "__module__": f"{pkg}.models", **attrs}
    return type(table.title().replace("_", ""), bases, ns)


@pytest.fixture
def make_module(monkeypatch):
    """``make_module(classes=[...])`` -> a module instance whose ``<pkg>.models`` holds them."""

    def build(*, name: str = "demo", classes=()):
        pkg = f"sm038pkg{next(_ids)}"
        models = types.ModuleType(f"{pkg}.models")
        for cls in classes:
            cls.__module__ = f"{pkg}.models"
            setattr(models, cls.__name__, cls)
        monkeypatch.setitem(sys.modules, pkg, types.ModuleType(pkg))
        monkeypatch.setitem(sys.modules, f"{pkg}.models", models)
        meta = types.SimpleNamespace(name=name)
        return type("DemoModule", (), {"__module__": f"{pkg}.module", "meta": meta})()

    return build


def _scoped(table="demo_scoped"):
    return _model("x", table, Column("tenant_id", String(50)), bases=(MultiTenantMixin,))


def _plain(table="demo_plain", *columns, **attrs):
    return _model("x", table, *columns, **attrs)


def _run(mod, *, multi_tenant=True, is_app=lambda _pkg: True):
    return check_unscoped_tables([mod], multi_tenant=multi_tenant, is_app=is_app)


def test_unscoped_table_is_flagged_once_per_module(make_module):
    mod = make_module(classes=[_plain("demo_a"), _plain("demo_b"), _scoped()])
    (diag,) = _run(mod)
    assert (diag.code, diag.level, diag.module_name) == ("SM038", DiagnosticLevel.WARNING, "demo")
    assert "'demo_a'" in diag.message
    assert "'demo_b'" in diag.message
    assert "demo_scoped" not in diag.message
    assert "MultiTenantMixin" in diag.suggestion
    assert '__tenant_scope__ = "global"' in diag.suggestion


def test_scoped_only_module_is_clean(make_module):
    assert _run(make_module(classes=[_scoped()])) == []


def test_child_table_reached_through_a_scoped_parent_is_not_flagged(make_module):
    parent = _scoped("demo_parent")
    child = _plain(
        "demo_child", Column("parent_id", Integer, ForeignKey("demo_parent.id"), nullable=False)
    )
    grandchild = _plain(
        "demo_grand", Column("child_id", Integer, ForeignKey("demo_child.id"), nullable=False)
    )
    assert _run(make_module(classes=[parent, child, grandchild])) == []


def test_child_of_an_unscoped_parent_is_flagged(make_module):
    parent = _plain("demo_parent")
    child = _plain(
        "demo_child", Column("parent_id", Integer, ForeignKey("demo_parent.id"), nullable=False)
    )
    (diag,) = _run(make_module(classes=[parent, child]))
    assert "'demo_child'" in diag.message
    assert "'demo_parent'" in diag.message


def test_link_to_a_scoped_table_in_another_module_is_flagged(make_module):
    """A deal that points at a contact has its own routes, so it needs its own scope."""
    owner = make_module(classes=[_scoped("demo_contact")], name="contacts")
    fk = Column("contact_id", Integer, ForeignKey("demo_contact.id"), nullable=False)
    deals = make_module(classes=[_plain("demo_deal", fk)], name="deals")
    (diag,) = check_unscoped_tables([owner, deals], multi_tenant=True, is_app=lambda _p: True)
    assert diag.module_name == "deals"


def test_optional_link_to_a_scoped_table_is_flagged(make_module):
    fk = Column("parent_id", Integer, ForeignKey("demo_parent.id"), nullable=True)
    (diag,) = _run(make_module(classes=[_scoped("demo_parent"), _plain("demo_note", fk)]))
    assert "'demo_note'" in diag.message


def test_explicit_global_opt_out_is_not_flagged(make_module):
    mod = make_module(classes=[_plain("demo_lookup", __tenant_scope__="global")])
    assert _run(mod) == []


def test_other_tenant_scope_value_does_not_opt_out(make_module):
    mod = make_module(classes=[_plain("demo_lookup", __tenant_scope__="tenant")])
    assert len(_run(mod)) == 1


def test_tenancy_off_reports_nothing(make_module):
    assert _run(make_module(classes=[_plain()]), multi_tenant=False) == []


def test_module_the_app_does_not_own_is_skipped(make_module):
    mod = make_module(classes=[_plain()])
    assert _run(mod, is_app=lambda _pkg: False) == []


def test_models_a_module_only_imports_are_not_its_own(make_module):
    foreign = _plain("demo_foreign")
    mod = make_module(classes=[_scoped()])
    sys.modules[type(mod).__module__.rsplit(".", 1)[0] + ".models"].Foreign = foreign
    foreign.__module__ = "elsewhere.models"
    assert _run(mod) == []


def test_module_without_models_is_ignored():
    mod = type(
        "M", (), {"__module__": "no_such_pkg.module", "meta": types.SimpleNamespace(name="m")}
    )()
    assert _run(mod) == []


@pytest.mark.parametrize("flag", [True, False])
def test_run_diagnostics_passes_the_hosts_multi_tenant_setting(monkeypatch, flag):
    seen = []
    monkeypatch.setattr(
        "simple_module_core.diagnostics._runner.ModuleDiagnostics",
        lambda: types.SimpleNamespace(run=lambda _modules: []),
    )
    monkeypatch.setattr(
        "simple_module_core.diagnostics._runner.check_unscoped_tables",
        lambda modules, *, multi_tenant: seen.append(multi_tenant) or [],
    )
    run_diagnostics([], multi_tenant=flag)
    assert seen == [flag]


def test_is_framework_package_reads_the_distribution_metadata(monkeypatch):
    class Dist:
        def __init__(self, urls):
            self.metadata = types.SimpleNamespace(get_all=lambda _key: urls)

    dists = {
        "simple_module_users": Dist(
            ["Repository, https://github.com/antosubash/simple_module_python"]
        ),
        "simple_module_orders": Dist([]),
        "acme_extras": Dist(
            ["Repository, https://github.com/antosubash/simple_module_python_extras"]
        ),
    }
    monkeypatch.setattr(
        "simple_module_core.diagnostics._tenant_scope._distribution", dists.__getitem__
    )
    names = {"users": ["simple_module_users"], "orders": ["simple_module_orders"]}
    names["extras"] = ["acme_extras"]
    lookup = lambda pkg: names.get(pkg, [])  # noqa: E731
    assert is_framework_package("users", lookup) is True
    assert is_framework_package("orders", lookup) is False
    assert is_framework_package("extras", lookup) is False
    assert is_framework_package("unknown", lookup) is False


@pytest.mark.parametrize(
    ("location", "direct_url", "expected"),
    [
        ("app/modules/orders", None, True),
        ("venv/lib/python3.12/site-packages", None, False),
        ("usr/lib/python3/dist-packages", None, False),
        (
            "venv/lib/python3.12/site-packages",
            '{"url": "file:///o.whl", "archive_info": {}}',
            False,
        ),
        ("venv/lib/python3.12/site-packages", '{"url": "file:///o", "dir_info": {}}', True),
        ("venv/lib/python3.12/site-packages", '{"url": "https://x/o", "vcs_info": {}}', False),
    ],
    ids=["source", "index", "debian", "wheel", "local-directory", "git"],
)
def test_only_source_the_author_holds_is_local(
    tmp_path, monkeypatch, location, direct_url, expected
):
    pkg = f"sm038local{next(_ids)}"
    root = tmp_path / location
    (root / pkg).mkdir(parents=True)
    (root / pkg / "__init__.py").touch()
    monkeypatch.syspath_prepend(str(root))
    dist = types.SimpleNamespace(read_text=lambda _name: direct_url)
    monkeypatch.setattr(
        "simple_module_core.diagnostics._tenant_scope._distribution", lambda _name: dist
    )
    assert is_local_package(pkg, lambda _pkg: ["orders-dist"]) is expected


def test_bundled_plugin_is_not_the_apps_even_as_local_source():
    assert is_local_package("tenants") is True
    assert is_app_package("tenants") is False
