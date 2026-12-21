"""Run module diagnostics from the command line.

Usage::

    python -m simple_module_core        # discover modules, run diagnostics
    make doctor                         # same thing, wrapped

Exits with status 1 if any ERROR-level diagnostics are reported.

i18n checks always run. ``SM_I18N_SUPPORTED_LOCALES`` (env or ``.env``)
declares the locale set this install promises, which also enables SM013 for a
namespace that never shipped one; with it unset, each namespace is checked
against the locale files it actually has, so key drift between two shipped
translations is still caught. Host-level ``host/locales/`` is picked up
relative to the project root (``SM_PROJECT_ROOT``, else the directory of the
discovered ``.env``, else the current working dir).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

from simple_module_core.diagnostics import (
    Diagnostic,
    DiagnosticLevel,
    print_diagnostics,
    run_diagnostics,
)
from simple_module_core.diagnostics._data_doctor import data_compatibility_diagnostics
from simple_module_core.diagnostics._dependencies import CODE as MISSING_DEPENDENCY_CODE
from simple_module_core.diagnostics._expression_index import sqlite_file_index_names
from simple_module_core.diagnostics._i18n import unknown_overrides_for
from simple_module_core.diagnostics._migration_doctor import migration_diagnostics
from simple_module_core.modules.discovery import (
    discover_modules,
    resolve_auth_provider,
    select_auth_provider,
    topological_sort,
)
from simple_module_core.runtime.exceptions import InvalidModuleError
from simple_module_core.settings.dotenv import find_env_file, parse_dotenv, resolve_database_url


def _load_i18n_settings_from_env() -> tuple[list[str] | None, str]:
    """Return ``(supported_locales, default_locale)``.

    ``supported_locales`` is ``None`` when ``SM_I18N_SUPPORTED_LOCALES`` is
    unset or unparseable — the diagnostic then falls back to the locale files
    each namespace ships rather than running no locale checks at all. The
    default locale always has a value, because a parity comparison needs to
    know which side is the source of truth.

    Reads env vars directly to avoid a dependency on ``simple_module_hosting``.
    Honors ``.env`` by merging it into ``os.environ`` if present (pydantic-
    settings isn't imported here).
    """
    for key, value in parse_dotenv().items():
        os.environ.setdefault(key, value)

    default = os.environ.get("SM_I18N_DEFAULT_LOCALE", "en")
    supported_raw = os.environ.get("SM_I18N_SUPPORTED_LOCALES")
    if not supported_raw:
        return None, default

    try:
        supported = json.loads(supported_raw)
    except json.JSONDecodeError:
        # Also accept comma-separated (e.g. "en,es,de").
        supported = [s.strip() for s in supported_raw.split(",") if s.strip()]

    if not isinstance(supported, list) or not supported:
        return None, default

    return supported, default


def _multi_tenant_enabled() -> bool:
    """``SM_MULTI_TENANT`` as pydantic reads it (``.env`` is merged in by the i18n loader)."""
    return os.environ.get("SM_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes", "on"}


def _database_url() -> str:
    """``SM_DATABASE_URL``, defaulting and anchored like ``Settings.database_url``."""
    return resolve_database_url()


def _database_dialect(url: str) -> str:
    """Extract the dialect without importing the hosting settings."""
    return url.split(":", 1)[0].split("+", 1)[0]


def _hosting_locales() -> Path | None:
    """The framework's own ``hosting`` catalog, found without importing it.

    It holds the setup wizard's and the admin overview's strings.

    The running app's ``build_i18n_registry`` always adds it, so doctor must
    too, or every ``hosting.*`` host override reads as unknown (SM027). Core
    may not import ``simple_module_hosting``: locate the package on disk.
    """
    try:
        spec = importlib.util.find_spec("simple_module_hosting")
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.origin:
        return None
    locales = Path(spec.origin).resolve().parent / "locales"
    return locales if locales.is_dir() else None


def _hosting_ui_locales() -> Path | None:
    """The shared ``ui`` catalog, which ships inside ``simple_module_hosting`` (#426)."""
    hosting = _hosting_locales()
    if hosting is None:
        return None
    ui = hosting.parent / "ui_locales"
    return ui if ui.is_dir() else None


def _discover_extra_locale_sources() -> list[tuple[str, str, Path]]:
    """Return ``[(reporter, namespace, path), ...]`` for hosting + host + ui locale dirs."""
    # Anchor on the same project root the `.env` was loaded from
    # (`parse_dotenv` walks up from the cwd) — resolving against the bare cwd
    # here would look for `host/locales` in the wrong directory whenever
    # doctor runs from a subdirectory.
    root = find_env_file().parent
    out: list[tuple[str, str, Path]] = []
    hosting_locales = _hosting_locales()
    if hosting_locales is not None:
        out.append(("simple_module_hosting", "hosting", hosting_locales))
    host_locales = root / "host" / "locales"
    if host_locales.is_dir():
        out.append(("host", "host", host_locales))
    ui_locales = _hosting_ui_locales()
    if ui_locales is not None:
        out.append(("simple_module_hosting/ui", "ui", ui_locales))
    return out


def run_doctor_checks() -> tuple[int, list[Diagnostic]]:
    """Run all doctor checks and return ``(modules_checked, diagnostics)``."""
    # ``make doctor`` exists specifically to surface broken modules. The
    # default (lenient) discovery would silently skip a module whose entry
    # point fails to load, so doctor would report "all clear" while a
    # feature was missing from the boot. Use strict and translate the
    # raised error into a diagnostic so the rest of the run still happens.
    try:
        modules = discover_modules(strict=True)
    except InvalidModuleError as exc:
        return (
            0,
            [
                Diagnostic(
                    level=DiagnosticLevel.ERROR,
                    code="SM001",
                    message=str(exc),
                    module_name="<discovery>",
                    suggestion=(
                        "Fix the entry point above (broken import, missing 'meta', "
                        "or a class that isn't a ModuleBase subclass). Re-run "
                        "`make doctor` once resolved."
                    ),
                )
            ],
        )

    if not modules:
        return 0, []

    # Mirror the host: only the configured auth provider is active, so doctor
    # reports on the same module set the app actually boots with.
    modules = select_auth_provider(modules, resolve_auth_provider())

    # Topological sort surfaces CircularDependencyError early.
    modules = topological_sort(modules)

    supported, default = _load_i18n_settings_from_env()
    extra = _discover_extra_locale_sources()

    unknown_overrides, override_findings = unknown_overrides_for(modules, extra, supported, default)

    database_url = _database_url()
    diagnostics = run_diagnostics(
        modules,
        i18n_supported_locales=supported,
        i18n_default_locale=default,
        i18n_extra_sources=extra,
        i18n_unknown_overrides=unknown_overrides,
        database_dialect=_database_dialect(database_url),
        existing_index_names=sqlite_file_index_names(database_url),
        multi_tenant=_multi_tenant_enabled(),
    )
    diagnostics.extend(override_findings)
    diagnostics.extend(migration_diagnostics(modules, database_url))
    diagnostics.extend(data_compatibility_diagnostics(modules, database_url))
    for module in modules:
        try:
            findings = tuple(module.doctor_diagnostics(database_url))
            if any(
                not isinstance(finding, Diagnostic)
                or not isinstance(finding.level, DiagnosticLevel)
                or not isinstance(finding.code, str)
                for finding in findings
            ):
                raise TypeError("Invalid module doctor diagnostic")
            diagnostics.extend(findings)
        except Exception:
            # Diagnostic hooks may touch credentials; do not print exception text.
            diagnostics.append(
                Diagnostic(
                    level=DiagnosticLevel.ERROR,
                    code="SM036",
                    module_name=module.meta.name,
                    message="The module's doctor_diagnostics hook failed.",
                    suggestion="Check the module's diagnostic hook and deployment configuration.",
                )
            )
    # A missing dependency only warns at a dev boot, but production refuses
    # to start with it (GH #501), so doctor reports it as what it will be.
    for finding in diagnostics:
        if finding.code == MISSING_DEPENDENCY_CODE:
            finding.level = DiagnosticLevel.ERROR
    return len(modules), diagnostics


def main() -> int:
    modules_checked, diagnostics = run_doctor_checks()
    if modules_checked == 0 and not diagnostics:
        print("No modules discovered. Is the project installed (`uv sync --all-packages`)?")
        return 0
    if not diagnostics:
        noun = "module" if modules_checked == 1 else "modules"
        print(f"✓ No issues found: {modules_checked} {noun} checked", file=sys.stderr)
        return 0
    print_diagnostics(diagnostics)

    errors = [d for d in diagnostics if d.level == DiagnosticLevel.ERROR]
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
