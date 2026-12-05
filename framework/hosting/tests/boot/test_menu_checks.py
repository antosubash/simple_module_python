"""SM037 reports structural menu drift without rejecting a boot."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from simple_module_core.diagnostics import DiagnosticLevel
from simple_module_core.modules.services import DiagnosticsState
from simple_module_core.web.admin_surface import AdminSurface
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection
from simple_module_hosting.boot._boot_checks import report_menu_structure
from simple_module_hosting.boot._menu_checks import check_menu_structure
from simple_module_hosting.boot.app_builder import create_app


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([MenuItem("Admin", "/admin/x/", section=MenuSection.SIDEBAR)], "adminSidebar"),
        ([MenuItem("App", "/app", section=MenuSection.ADMIN_SIDEBAR)], "/admin/"),
        ([MenuItem("Odd", "/odd", group="Widgets")], "unknown group"),
        ([MenuItem("Orphan", "/o", parent="missing")], "parent"),
        ([MenuItem("A", "/a", key="same"), MenuItem("B", "/b", key="same")], "duplicate key"),
        (
            [
                MenuItem("A", "/a", key="a"),
                MenuItem("B", "/b", key="b", parent="a"),
                MenuItem("C", "/c", parent="b"),
            ],
            "parent",
        ),
    ],
)
def test_menu_structure_warning(items, message):
    registry = MenuRegistry()
    with registry.admin_surface(AdminSurface(prefix="/admin/x")):
        registry.add_many(items)
    found = check_menu_structure(registry)
    assert found
    assert all(d.code == "SM037" and d.level == DiagnosticLevel.WARNING for d in found)
    assert any(message in d.message for d in found)
    if message == "adminSidebar":
        assert "/admin/" in found[0].message


def test_clean_registry():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("App", "/app", key="app", group="Content"),
            MenuItem(
                "Admin", "/admin/x", key="admin", group="Access", section=MenuSection.ADMIN_SIDEBAR
            ),
            MenuItem("Child", "/admin/x/child", key="child", parent="admin"),
        ]
    )
    assert check_menu_structure(registry) == []


def test_check_applies_host_overrides():
    registry = MenuRegistry()
    registry.add(MenuItem("Admin", "/admin/x", key="admin", group="Wrong"))
    registry.override("admin", section=MenuSection.ADMIN_SIDEBAR, group="access")
    assert check_menu_structure(registry) == []


def test_report_retains_findings_and_reruns():
    registry = MenuRegistry()
    registry.add(MenuItem("Orphan", "/o", key="o", parent="missing"))
    app = FastAPI()
    app.state.sm = SimpleNamespace(menu_registry=registry)
    state = DiagnosticsState(runner=list)
    found = report_menu_structure(app, state)
    assert found and state.results == found
    registry.override("o", parent="")
    assert state.rerun() == []


def test_framework_static_menu_is_sm037_clean(settings):
    app = create_app(settings)
    registry = app.state.sm.menu_registry
    assert check_menu_structure(registry) == []
    assert all(item.key for item in registry.all_items)
    assert (
        next(item for item in registry.all_items if item.label == "Logs").parent
        == "background_tasks.tasks"
    )
    expected = {
        "Dashboard": "",
        "Files": "content",
        "Organisations": "organisation",
        "Members": "organisation",
        "Organisation settings": "organisation",
        "Users": "access",
        "Permissions": "access",
        "Sharing": "access",
        "API tokens": "access",
        "Tenants": "access",
        "Branding": "appearance",
        "Settings": "system",
        "Feature flags": "system",
        "Background tasks": "system",
        "Audit log": "system",
        "Doctor": "system",
    }
    for item in registry.all_items:
        if item.label in expected and item.section in (
            MenuSection.SIDEBAR,
            MenuSection.ADMIN_SIDEBAR,
        ):
            assert item.group == expected[item.label], item


async def test_framework_menu_is_sm037_clean(app):
    assert check_menu_structure(app.state.sm.menu_registry) == []


def test_development_boot_reports_menu_checks(settings, monkeypatch):
    monkeypatch.setattr("simple_module_hosting.boot._dev_boot.run_diagnostics", lambda *a, **k: [])
    monkeypatch.setattr(
        "simple_module_hosting.boot._dev_boot.emit_frontend_types_for_modules", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "simple_module_hosting.frontend.manifest.write_module_pages_manifest", lambda *a, **k: None
    )
    dev_settings = settings.model_copy(update={"environment": "development"})

    def customize(app):
        registry = app.state.sm.menu_registry
        with registry.admin_surface(AdminSurface(prefix="/admin/broken")):
            registry.add(MenuItem("Broken", "/admin/broken", section=MenuSection.SIDEBAR))

    app = create_app(dev_settings, customize=customize)
    assert any(
        d.code == "SM037" and "/admin/broken" in d.message for d in app.state.sm.diagnostics.results
    )


def test_plain_admin_paths_without_admin_surface_stay_in_app_layout():
    registry = MenuRegistry()
    registry.add(MenuItem("News", "/admin/news/", group="content"))
    assert check_menu_structure(registry) == []


def test_admin_surface_prefix_is_scoped_and_includes_exact_path():
    registry = MenuRegistry()
    with registry.admin_surface(AdminSurface(prefix="/admin/news")):
        registry.add(MenuItem("Surface", "/admin/news?view=all", section=MenuSection.SIDEBAR))
    registry.add(MenuItem("Legacy app", "/admin/newsletter/"))
    found = check_menu_structure(registry)
    assert len(found) == 1
    assert found[0].code == "SM037" and "Surface" in found[0].message
    assert "adminSidebar" in found[0].message
