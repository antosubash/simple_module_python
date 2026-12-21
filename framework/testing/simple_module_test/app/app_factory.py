"""Build a minimal FastAPI app wrapping one or more modules for isolated testing."""

from __future__ import annotations

from fastapi import FastAPI
from simple_module_core import ModuleBase
from simple_module_core.modules.discovery import topological_sort
from simple_module_db.schema._metadata import prepare_module_models
from simple_module_hosting.boot._module_routes import wire_fallback_routes
from simple_module_hosting.boot.app_builder import wire_module_routes
from simple_module_hosting.config._settings_registration import run_register_settings

from simple_module_test.app._settings import build_test_settings


def _missing_dependencies(instances: list[ModuleBase]) -> dict[str, list[str]]:
    """``{module: [depends_on names not among the instances]}``."""
    present = {inst.meta.name for inst in instances}
    return {
        inst.meta.name: missing
        for inst in instances
        if (missing := [dep for dep in inst.meta.depends_on if dep not in present])
    }


def _describe_missing(missing: dict[str, list[str]]) -> str:
    return "; ".join(
        f"module {name} depends on {', '.join(deps)} which was not passed"
        for name, deps in missing.items()
    )


def build_test_app(
    module: ModuleBase | type[ModuleBase],
    *extra_modules: ModuleBase | type[ModuleBase],
    register_settings: bool = True,
) -> FastAPI:
    """Return a FastAPI app that mounts only the given module(s).

    Accepts module classes (instantiated lazily) or pre-built instances.
    Stores ``app.state.module`` (the first module) and ``app.state.modules``
    (all mounted instances). When ``register_settings`` is ``True``, modules
    are sorted in dependency order and wired via ``run_register_settings``
    with test-safe ``app.state.boot_settings`` initialized first.
    """
    instances = [mod() if isinstance(mod, type) else mod for mod in (module, *extra_modules)]
    ordered = topological_sort(instances, strict=False)

    app = FastAPI()
    app.state.module = instances[0]
    app.state.modules = instances
    app.state.boot_settings = build_test_settings(isolated=True)
    if register_settings:
        try:
            run_register_settings(app, ordered)
        except (KeyError, AttributeError) as exc:
            missing = _missing_dependencies(ordered)
            if not missing:
                raise
            raise RuntimeError(
                f"build_test_app: {_describe_missing(missing)}. Registering settings failed "
                f"with {type(exc).__name__}: {exc}. Pass the missing module(s) to "
                "build_test_app as well, ahead of the module under test."
            ) from exc
    for instance in ordered:
        wire_module_routes(app, instance)
    for instance in ordered:
        wire_fallback_routes(app, instance)
    prepare_module_models(ordered)
    return app
