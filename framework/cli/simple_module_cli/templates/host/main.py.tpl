"""Host entry point; installed modules are discovered by the framework."""

from simple_module_hosting.boot.host import build_host_app, configure_default_workers


def create_app():
    """Build the host FastAPI application."""
    return build_host_app(__file__, app_name="{{APP_DISPLAY_NAME}}", routers=("routes:router",))


app = create_app()

if __name__ == "__main__":
    import uvicorn

    configure_default_workers(app)
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=app.state.sm.settings.is_development)
