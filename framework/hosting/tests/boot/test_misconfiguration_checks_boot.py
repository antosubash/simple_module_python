"""SM040-SM044 on a real app: clean for the bundled modules, reported on a development boot."""

from pathlib import Path

from fastapi import Depends
from simple_module_core.web.menu import MenuItem, MenuSection
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.boot._boot_checks import _misconfigurations
from simple_module_hosting.boot.app_builder import create_app

_CODES = {"SM040", "SM042", "SM043", "SM044"}


def test_bundled_modules_have_no_misconfiguration_findings(settings):
    app = create_app(settings)

    assert _misconfigurations(app, Path.cwd()) == []


def test_development_boot_reports_and_doctor_screen_reruns(settings, monkeypatch):
    monkeypatch.setattr("simple_module_hosting.boot._dev_boot.run_diagnostics", lambda *a, **k: [])
    monkeypatch.setattr(
        "simple_module_hosting.boot._dev_boot.emit_frontend_types_for_modules", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "simple_module_hosting.frontend.manifest.write_module_pages_manifest", lambda *a, **k: None
    )
    dev_settings = settings.model_copy(update={"environment": "development"})

    def customize(app):
        @app.delete("/api/widgets/{id}", dependencies=[Depends(RequiresPermission("users.view"))])
        async def remove_widget(id: int) -> None: ...

        @app.get("/api/widgets/", dependencies=[Depends(RequiresPermission("widgets.vew"))])
        async def browse_widgets() -> None: ...

        registry = app.state.sm.menu_registry
        registry.add(MenuItem("Widgets", "/widgets", section=MenuSection.NAVBAR, icon="widgit"))

    app = create_app(dev_settings, customize=customize)

    codes = {d.code for d in app.state.sm.diagnostics.results} & _CODES
    assert codes == _CODES
    assert {d.code for d in app.state.sm.diagnostics.rerun()} >= _CODES


def test_two_modules_with_the_same_permission_warn_and_the_app_still_boots(settings, monkeypatch):
    from simple_module_core.access.permissions import PermissionRegistry

    monkeypatch.setattr("simple_module_hosting.boot._dev_boot.run_diagnostics", lambda *a, **k: [])
    monkeypatch.setattr(
        "simple_module_hosting.boot._dev_boot.emit_frontend_types_for_modules", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "simple_module_hosting.frontend.manifest.write_module_pages_manifest", lambda *a, **k: None
    )
    original = PermissionRegistry.set_owner

    def clash(self, name):
        original(self, name)
        if name == "Settings":  # claim another module's key
            self.add("dashboard.view")

    monkeypatch.setattr(PermissionRegistry, "set_owner", clash)
    dev_settings = settings.model_copy(update={"environment": "development"})

    app = create_app(dev_settings)
    (found,) = [d for d in app.state.sm.diagnostics.results if d.code == "SM041"]
    assert "'dashboard.view'" in found.message
