"""Host entry point; installed modules are discovered by the framework."""

from simple_module_hosting.boot.host import build_host_app


def create_app():
    """Build the host FastAPI application."""
    return build_host_app(__file__, app_name="{{HOST_NAME}}", routers=("routes:router",))


app = create_app()

if __name__ == "__main__":
    import os

    import uvicorn

    if not app.state.sm.settings.is_development:
        os.environ.setdefault("WEB_CONCURRENCY", "2")
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=app.state.sm.settings.is_development)
