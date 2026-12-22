"""Diagnostics that need the built app, so cannot run from ``make doctor``.

SM025 runs in every environment; SM031 (unguarded ``/api`` routes), SM037
(menu structure) and SM040/SM042/SM043/SM044 (permissions, menu entries) run after
registration at the end of a development boot.

The module diagnostics in Phase 2 see only module classes and the source tree.
A check about what modules *registered* has to wait until after Phase 5, and
unlike the source-tree checks it is meaningful in production too.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from simple_module_core.diagnostics import Diagnostic, check_tenant_resolver
from simple_module_core.diagnostics._collisions import permission_key_collisions
from simple_module_core.modules.app_state import get_tenant_resolver

from simple_module_hosting.pipeline._permission_checks import (
    check_unknown_permissions,
    check_write_behind_read,
)
from simple_module_hosting.pipeline._route_access import check_unguarded_api_routes

from ._menu_checks import check_menu_structure
from ._menu_lint import check_menu_entries, module_source_roots

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI
    from simple_module_core.modules.services import DiagnosticsState

logger = logging.getLogger(__name__)


def _fold_into_doctor(
    diagnostics_state: DiagnosticsState,
    found: list[Diagnostic],
    rerun: Callable[[], list[Diagnostic]],
) -> None:
    runner = diagnostics_state.runner
    if runner is not None:
        diagnostics_state.runner = lambda: [*runner(), *rerun()]
        diagnostics_state.results = [*diagnostics_state.results, *found]


def _tenant_checks(app: FastAPI, settings: Any) -> list[Diagnostic]:
    return check_tenant_resolver(
        multi_tenant=bool(getattr(settings, "multi_tenant", False)),
        resolver=get_tenant_resolver(app),
    )


def report_tenant_resolution(
    app: FastAPI, settings: Any, diagnostics_state: DiagnosticsState
) -> list[Diagnostic]:
    """SM025: report, and fold into the Doctor screen's results when it has a runner."""
    found = _tenant_checks(app, settings)
    if found and not settings.is_development:
        for diag in found:
            logger.warning("%s", diag)
    _fold_into_doctor(diagnostics_state, found, lambda: _tenant_checks(app, settings))
    return found


def report_unguarded_routes(app: FastAPI, diagnostics_state: DiagnosticsState) -> list[Diagnostic]:
    """SM031 (dev boot only): retain for serving-process output and Doctor."""
    found = check_unguarded_api_routes(app)
    _fold_into_doctor(diagnostics_state, found, lambda: check_unguarded_api_routes(app))
    return found


def report_menu_structure(app: FastAPI, diagnostics_state: DiagnosticsState) -> list[Diagnostic]:
    """SM037 (dev boot only): retain menu warnings for serving output and Doctor."""
    registry = app.state.sm.menu_registry
    found = check_menu_structure(registry)
    _fold_into_doctor(diagnostics_state, found, lambda: check_menu_structure(registry))
    return found


def _misconfigurations(app: FastAPI, project_root: Path) -> list[Diagnostic]:
    sm = app.state.sm
    return [
        *permission_key_collisions(sm.permissions.key_owners),
        *check_unknown_permissions(app, sm.permissions, sm.menu_registry),
        *check_write_behind_read(app),
        *check_menu_entries(sm.menu_registry, module_source_roots(sm.modules, project_root)),
    ]


def report_misconfigurations(
    app: FastAPI, diagnostics_state: DiagnosticsState, project_root: Path
) -> list[Diagnostic]:
    """SM040-SM044 (dev boot only): permissions and menu entries that cannot work."""
    found = _misconfigurations(app, project_root)
    _fold_into_doctor(diagnostics_state, found, lambda: _misconfigurations(app, project_root))
    return found


def report_dev_boot_checks(
    app: FastAPI, diagnostics_state: DiagnosticsState, project_root: Path
) -> None:
    """Every check that needs the built app and runs only at a development boot."""
    report_unguarded_routes(app, diagnostics_state)  # SM031
    report_menu_structure(app, diagnostics_state)  # SM037
    report_misconfigurations(app, diagnostics_state, project_root)  # SM040-SM044


__all__ = [
    "report_dev_boot_checks",
    "report_menu_structure",
    "report_misconfigurations",
    "report_tenant_resolution",
    "report_unguarded_routes",
]
