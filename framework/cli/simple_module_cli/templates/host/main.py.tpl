"""Host entry point; installed modules are discovered by the framework."""

from simple_module_hosting.boot.host import build_host_app


def create_app():
    """Build the host FastAPI application."""
    return build_host_app(__file__, app_name="{{APP_DISPLAY_NAME}}", routers=("routes:router",))


app = create_app()

if __name__ == "__main__":
    import os

    import uvicorn

    if not app.state.sm.settings.is_development:
        db_url = str(getattr(app.state.sm.settings, "database_url", "") or "").lower()
        default_workers = "1" if db_url.startswith("sqlite") else "2"
        os.environ.setdefault("WEB_CONCURRENCY", default_workers)
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=app.state.sm.settings.is_development)
