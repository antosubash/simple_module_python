"""SM038: a multi-tenant app owns a table that every organisation can read.

Duck-typed on SQLAlchemy ``Table`` objects (core does not depend on SQLAlchemy),
like the SM024 checks next door in ``_tenancy.py``.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Iterable
from functools import cache
from importlib.metadata import distribution as _distribution
from importlib.metadata import entry_points, packages_distributions
from typing import TYPE_CHECKING, Any

from simple_module_core.diagnostics._tenancy import _is_tenant_scoped
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel
from simple_module_core.modules._module_conventions import get_module_package_name
from simple_module_core.modules.discovery import ENTRY_POINT_GROUP

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

logger = logging.getLogger(__name__)

# Every distribution the framework repo publishes (framework packages and its
# bundled plugins) points its ``Repository`` URL here; an app's own modules do not.
FRAMEWORK_REPOSITORY = "github.com/antosubash/simple_module_python"

TENANT_SCOPE_ATTR = "__tenant_scope__"
TENANT_SCOPE_GLOBAL = "global"


def is_framework_package(
    package: str, dist_names: Callable[[str], list[str]] | None = None
) -> bool:
    """Whether top-level ``package`` ships from the framework repo, by its metadata.

    Reads the owning distribution's ``Project-URL`` rather than keeping a list of
    names that goes stale as bundled plugins come and go. A package no installed
    distribution owns is not the framework's.
    """
    names = (dist_names or _dist_names)(package)
    for name in names:
        try:
            urls = _distribution(name).metadata.get_all("Project-URL") or []
        except Exception:  # pragma: no cover - a broken dist-info is not ours to report
            continue
        if any(FRAMEWORK_REPOSITORY in url for url in urls):
            return True
    return False


@cache
def _package_distributions() -> dict[str, list[str]]:
    """Top-level package -> owning distributions.

    The module entry points come first: an editable install lists them in its
    ``entry_points.txt`` even where ``packages_distributions()`` cannot see the
    package. That function fills in whatever the entry points do not name.
    """
    found: dict[str, list[str]] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.dist is not None:
            found.setdefault(ep.value.split(":")[0].split(".")[0], []).append(ep.dist.name)
    for pkg, dists in packages_distributions().items():
        found.setdefault(pkg, list(dists))
    return found


def _dist_names(package: str) -> list[str]:
    return _package_distributions().get(package, [])


def _model_classes(mod: ModuleBase) -> list[type]:
    """Mapped classes the module's own ``models`` defines (not ones it imports)."""
    pkg = get_module_package_name(mod)
    try:
        models = importlib.import_module(f"{pkg}.models")
    except ModuleNotFoundError:
        return []
    except Exception:  # pragma: no cover - a broken models module fails elsewhere, loudly
        logger.debug("Could not import %s.models for SM038", pkg, exc_info=True)
        return []
    found: dict[str, type] = {}
    for value in vars(models).values():
        table = getattr(value, "__table__", None)
        if (
            isinstance(value, type)
            and table is not None
            and hasattr(table, "columns")
            and value.__module__.split(".")[0] == pkg
        ):
            found.setdefault(table.name, value)
    return list(found.values())


def _parent_tables(table: Any) -> set[str]:
    """Names of the tables a row of ``table`` cannot exist without.

    An optional foreign key is a link, not ownership: such a row stands alone.
    """
    names: set[str] = set()
    for fk in table.foreign_keys:
        if fk.parent.nullable:
            continue
        # ``target_fullname`` is "table.column" (or "schema.table.column") and
        # resolves without the referenced table being in the same MetaData.
        parts = str(fk.target_fullname).split(".")
        if len(parts) >= 2:
            names.add(parts[-2])
    return names


def _scoped_tables(classes: list[type]) -> set[str]:
    """One module's scoped tables: ``MultiTenantMixin`` models and their children.

    Only within the module: its author reaches a line item through its invoice. A
    table that points at another module's scoped table (a deal's contact) has
    routes of its own and must be scoped itself.
    """
    scoped = {cls.__table__.name for cls in classes if _is_tenant_scoped(cls)}
    parents = {cls.__table__.name: _parent_tables(cls.__table__) for cls in classes}
    while found := {n for n, p in parents.items() if n not in scoped and p & scoped}:
        scoped |= found
    return scoped


def check_unscoped_tables(
    modules: Iterable[ModuleBase],
    *,
    multi_tenant: bool,
    is_framework: Callable[[str], bool] = is_framework_package,
) -> list[Diagnostic]:
    """SM038: a multi-tenant app owns a table that every organisation can read.

    A model without ``MultiTenantMixin`` is shared by all tenants: with
    ``multi_tenant`` on, one organisation reads and writes another's rows and
    nothing complains. Flagged per module, for the modules the app owns (not the
    framework's bundled plugins, whose tables are global or scoped on purpose).
    Not flagged: tables of a ``MultiTenantMixin`` model, their child tables in the
    same module (a required foreign key to the parent), and models that opt out
    with ``__tenant_scope__ = "global"``.
    """
    if not multi_tenant:
        return []
    diags: list[Diagnostic] = []
    for mod in modules:
        if is_framework(get_module_package_name(mod)):
            continue
        classes = _model_classes(mod)
        scoped = _scoped_tables(classes)
        loose = sorted(
            cls.__table__.name
            for cls in classes
            if cls.__table__.name not in scoped
            and getattr(cls, TENANT_SCOPE_ATTR, None) != TENANT_SCOPE_GLOBAL
        )
        if not loose:
            continue
        diags.append(
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code="SM038",
                message=(
                    f"multi_tenant is on but table(s) {', '.join(repr(t) for t in loose)} "
                    "are not tenant-scoped — every organisation reads and writes the same rows"
                ),
                module_name=mod.meta.name,
                suggestion=(
                    "Add MultiTenantMixin to the model (and require_tenant() to its routes), "
                    f'or mark it shared on purpose with {TENANT_SCOPE_ATTR} = "global"'
                ),
            )
        )
    return diags


__all__ = ["check_unscoped_tables", "is_framework_package"]
