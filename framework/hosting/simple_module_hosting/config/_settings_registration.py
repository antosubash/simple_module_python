"""Host-settings registration and its SM012 check (split from ``_phase_helpers``)."""

from __future__ import annotations

from fastapi import FastAPI
from simple_module_core.access.file_access import FileAccessPolicyRegistry
from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_core.settings.module_settings import register_module_settings

from simple_module_hosting.config._app_name import with_api_title_default
from simple_module_hosting.config._host_services import _HostServices
from simple_module_hosting.config._preapp_config import HOST_PACKAGE
from simple_module_hosting.config.host_settings import HostSettings


def register_host_settings(app: FastAPI) -> None:
    """Register host-level settings under ``package="host"`` (DB-backed).

    The registry belongs to the framework (#500), so this no longer depends on
    the ``settings`` plugin having registered first, or being enabled at all.
    """
    cls = with_api_title_default(HostSettings, getattr(app.state, "app_name", None))
    register_module_settings(app, HOST_PACKAGE, cls, lambda s: _HostServices(settings=s))


_POLICY_MODULES_ATTR = "_sm_file_access_policy_modules"


def _policy_keys(app: FastAPI) -> frozenset[str]:
    registry = getattr(app.state, "file_access_policies", None)
    if not isinstance(registry, FileAccessPolicyRegistry):
        return frozenset()
    return frozenset(owner for owner, _ in registry.items())


def _definition_keys(app: FastAPI) -> frozenset[str]:
    """Keys in the Settings registry (``app.state.settings.registry``), if one exists.

    Read by duck typing: hosting must not import the ``settings`` plugin.
    """
    registry = getattr(getattr(app.state, "settings", None), "registry", None)
    definitions = getattr(registry, "all_definitions", None)
    if definitions is None:
        return frozenset()
    return frozenset(d.key for d in definitions)


def run_register_settings(app: FastAPI, modules: list) -> None:
    """Run each module's register_settings(app) and record which added something.

    "Added something" is a file access policy or a definition in the Settings
    registry: a module that only declares keys has no state of its own.
    """
    attributed: set[str] = set()
    for mod in modules:
        before = (_policy_keys(app), _definition_keys(app))
        mod.register_settings(app)
        if (_policy_keys(app), _definition_keys(app)) != before:
            attributed.add(mod.meta.name)
    setattr(app.state, _POLICY_MODULES_ATTR, frozenset(attributed))


def _has_file_access_policy(app: FastAPI, module_name: str, candidates: tuple[str, ...]) -> bool:
    attributed = getattr(app.state, _POLICY_MODULES_ATTR, None)
    if isinstance(attributed, frozenset):
        return module_name in attributed
    return any(
        owner == candidate or owner.startswith(f"{candidate}.")
        for owner in _policy_keys(app)
        for candidate in candidates
        if candidate
    )


def check_settings_registration(app: FastAPI, modules: list) -> list[Diagnostic]:
    """SM012: warn if a module overrides register_settings but added nothing to app.state.

    Must run after Phase 4 (register_settings) and therefore can't join the
    Phase 2 diagnostics pass; the caller retains these findings for Doctor and
    the serving process's startup report.
    """
    diagnostics: list[Diagnostic] = []
    for mod in modules:
        cls = type(mod)
        if "register_settings" not in cls.__dict__:
            continue
        # Match the convention actually used by modules: `app.state.<package>`
        # (snake_case package name, e.g. `background_tasks`), which aligns
        # with Settings-module autodiscovery in `settings.module_settings.discovery`.
        package = cls.__module__.split(".", 1)[0]
        candidates = (package, mod.meta.name.lower())
        if any(hasattr(app.state, c) for c in candidates) or _has_file_access_policy(
            app, mod.meta.name, candidates
        ):
            continue
        mod_prefix = package
        diagnostics.append(
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code="SM012",
                message="register_settings() was overridden but added nothing to app.state",
                module_name=mod.meta.name,
                suggestion=(
                    f"Store your module state on app.state "
                    f"(e.g., app.state.{mod_prefix} = {mod.meta.name}Services(...)) "
                    f"or register a file access policy for {mod_prefix}"
                ),
            )
        )
    return diagnostics
