"""SimpleModule Host — entry point."""

from simple_module_hosting.boot.host import build_host_app

from host.routes import HOST_ROUTERS

app = build_host_app(__file__, routers=HOST_ROUTERS)

from simple_module_core.web.menu import MenuItem, MenuSection  # noqa: E402

from host.e2e_inertia import mount_if_development as mount_e2e_inertia_if_development  # noqa: E402

repo_url = "https://github.com/antosubash/simple_module_python"
app.state.sm.menu_registry.add_many(
    [
        MenuItem(
            label=label,
            label_key=f"ui.public_nav.{label_key}",
            url=url,
            section=MenuSection.NAVBAR,
            requires_auth=False,
        )
        for label, label_key, url in (
            ("Docs", "docs", f"{repo_url}#readme"),
            ("Modules", "modules", f"{repo_url}/tree/main/modules"),
            ("GitHub", "github", repo_url),
        )
    ]
)
# Fixture pages for tests/e2e/inertia/; development only.
mount_e2e_inertia_if_development(app, app.state.sm.settings)

if __name__ == "__main__":
    import os

    import uvicorn

    if not app.state.sm.settings.is_development:
        db_url = str(getattr(app.state.sm.settings, "database_url", "") or "").lower()
        default_workers = "1" if db_url.startswith("sqlite") else "2"
        os.environ.setdefault("WEB_CONCURRENCY", default_workers)
    uvicorn.run(
        "host.main:app",
        host="0.0.0.0",
        port=8000,
        reload=app.state.sm.settings.is_development,
    )
