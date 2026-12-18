"""Build a minimal FastAPI app wrapping one or more modules for isolated testing."""

from __future__ import annotations

from fastapi import FastAPI
from simple_module_core import ModuleBase
from simple_module_hosting.boot._module_routes import wire_fallback_routes
from simple_module_hosting.boot.app_builder import wire_module_routes


def build_test_app(
    module: ModuleBase | type[ModuleBase],
    *extra_modules: ModuleBase | type[ModuleBase],
    register_settings: bool = True,
) -> FastAPI:
    """Return a FastAPI app that mounts only the given module(s).

    Accepts module classes (instantiated lazily) or pre-built instances.
    Stores ``app.state.module`` (the first module) and ``app.state.modules``
    (all mounted instances). When ``register_settings`` is ``True``, each
    module's :meth:`~ModuleBase.register_settings` runs before routes are
    wired so tests don't need the full :func:`simple_module_hosting.create_app`
    machinery.
    """
    instances = [mod() if isinstance(mod, type) else mod for mod in (module, *extra_modules)]

    app = FastAPI()
    app.state.module = instances[0]
    app.state.modules = instances
    if register_settings:
        for instance in instances:
            instance.register_settings(app)
    for instance in instances:
        wire_module_routes(app, instance)
    for instance in instances:
        wire_fallback_routes(app, instance)
    return app
