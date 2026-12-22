"""SM038: a multi-tenant app maps a table that every organisation can read.

Duck-typed on SQLAlchemy ``Table`` objects (core does not depend on SQLAlchemy),
like the SM024 checks next door in ``_tenancy.py``.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable, Iterable
from functools import cache
from importlib.metadata import PackageNotFoundError, entry_points, packages_distributions
from importlib.metadata import distribution as _distribution
from pathlib import Path
from typing import TYPE_CHECKING, Any

from simple_module_core.diagnostics._tenancy import _is_tenant_scoped, import_models
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel
from simple_module_core.modules._module_conventions import get_module_package_name
from simple_module_core.modules.discovery import ENTRY_POINT_GROUP

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

# Every distribution the framework repo publishes (framework packages and its
# bundled plugins) points its ``Repository`` URL here; an app's own modules do not.
FRAMEWORK_REPOSITORY = "github.com/antosubash/simple_module_python"

# Debian's system Python installs into ``dist-packages``.
_INSTALL_DIRS = frozenset({"site-packages", "dist-packages"})

TENANT_SCOPE_ATTR = "__tenant_scope__"
TENANT_SCOPE_GLOBAL = "global"


def _is_framework_url(project_url: str) -> bool:
    """``project_url`` is a ``"Label, URL"`` entry; another repo may share the prefix."""
    _, found, rest = project_url.partition(FRAMEWORK_REPOSITORY)
    return bool(found) and rest.removesuffix(".git")[:1] in ("", "/", "#", "?")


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
        if any(_is_framework_url(url) for url in urls):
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


def is_local_package(package: str, dist_names: Callable[[str], list[str]] | None = None) -> bool:
    """Whether ``package`` is source the app's author holds, not a downloaded install.

    True for workspace members, editable installs and anything else outside
    ``site-packages``, and for a copied install of a local directory (PEP 610
    ``direct_url.json`` with ``dir_info``). False for an index, wheel or git install.
    """
    module = importlib.import_module(package)
    paths = [Path(p) for p in getattr(module, "__path__", ())]
    if not any(_INSTALL_DIRS.intersection(path.parts) for path in paths):
        return True
    for name in (dist_names or _dist_names)(package):
        try:
            direct_url = json.loads(_distribution(name).read_text("direct_url.json") or "{}")
        except (PackageNotFoundError, ValueError):
            continue
        if "dir_info" in direct_url:
            return True
    return False


def is_app_package(package: str) -> bool:
    """Whether the app's author can edit ``package``: local source, not the framework's."""
    return is_local_package(package) and not is_framework_package(package)


def _model_classes(mod: ModuleBase) -> list[type]:
    """Mapped classes the module's own ``models`` defines (not ones it imports)."""
    pkg = get_module_package_name(mod)
    found: dict[str, type] = {}
    for value in import_models(mod, "SM038").values():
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
    is_app: Callable[[str], bool] = is_app_package,
) -> list[Diagnostic]:
    """SM038: a multi-tenant app maps a table that every organisation can read.

    A model without ``MultiTenantMixin`` is shared by all tenants: with
    ``multi_tenant`` on, one organisation reads and writes another's rows and
    nothing complains. Flagged per module, for modules the app's author can fix:
    not the framework's bundled plugins, nor packages installed from an index or
    git, whose tables are their own author's decision.
    Not flagged: tables of a ``MultiTenantMixin`` model, their child tables in the
    same module (a required foreign key to the parent), and models that opt out
    with ``__tenant_scope__ = "global"``.
    """
    if not multi_tenant:
        return []
    diags: list[Diagnostic] = []
    for mod in modules:
        if not is_app(get_module_package_name(mod)):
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


__all__ = [
    "check_unscoped_tables",
    "is_app_package",
    "is_framework_package",
    "is_local_package",
]
