"""Tenancy diagnostics.

SM024: a unique key on a tenant-scoped table that ignores the tenant.

On a ``MultiTenantMixin`` table every business key is per tenant. A unique
constraint without ``tenant_id`` in it means the first tenant to claim a value
(a slug, a filename, a name) locks every other tenant out of it — and the
resulting IntegrityError tells the second tenant the value exists elsewhere.

Duck-typed on SQLAlchemy ``Table`` objects (core does not depend on
SQLAlchemy). Only tables of models that inherit ``MultiTenantMixin`` count: a
plain ``tenant_id`` column (the ``tenants`` registry's own tables) carries no
isolation and no per-tenant key rule.

SM025: ``multi_tenant`` is on but no module registered
``app.state.tenant_resolver`` — see :func:`check_tenant_resolver`.

SM038 (a table with no tenant scope) lives in ``_tenant_scope.py``.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any

from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel
from simple_module_core.modules._module_conventions import get_module_package_name

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

logger = logging.getLogger(__name__)

TENANT_COLUMN = "tenant_id"


def _unique_keys(table: Any) -> Iterator[tuple[str, set[str]]]:
    """Yield ``(label, column names)`` for every unique key except the PK."""
    for col in table.columns:
        if col.unique and not col.primary_key:
            yield f"column '{col.name}'", {col.name}
    for constraint in table.constraints:
        if type(constraint).__name__ == "UniqueConstraint":
            cols = {c.name for c in constraint.columns}
            yield f"unique constraint {sorted(cols)}", cols
    for index in table.indexes:
        if index.unique:
            cols = {c.name for c in index.columns}
            label = f"unique index '{index.name}'"
            # Expression indexes (lower(email)) expose no plain columns; treat
            # them as not containing the tenant — they are just as global.
            yield label, cols


def check_tenant_unique_keys(tables: Iterable[Any], module_name: str) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    for table in tables:
        if TENANT_COLUMN not in table.columns:
            continue
        reported: set[frozenset[str]] = set()
        for label, cols in _unique_keys(table):
            # ``unique=True`` surfaces both as a column flag and as a
            # UniqueConstraint; report each key once. Expression indexes have
            # no plain columns and are always reported.
            key = frozenset(cols)
            if TENANT_COLUMN in cols or (cols and key in reported):
                continue
            reported.add(key)
            diags.append(
                Diagnostic(
                    level=DiagnosticLevel.WARNING,
                    code="SM024",
                    message=(
                        f"Tenant-scoped table '{table.name}' has a {label} that does "
                        f"not include '{TENANT_COLUMN}' — two tenants cannot both own a value"
                    ),
                    module_name=module_name,
                    suggestion=(
                        "Make the key per tenant: add tenant_id to the constraint, "
                        "e.g. Index(..., 'tenant_id', 'slug', unique=True)"
                    ),
                )
            )
    return diags


def _is_tenant_scoped(cls: type) -> bool:
    return any(base.__name__ == "MultiTenantMixin" for base in cls.__mro__[1:])


def import_models(mod: ModuleBase, code: str) -> dict[str, Any]:
    """Names in the module's ``models``; empty when it has none or it does not import."""
    pkg = get_module_package_name(mod)
    try:
        return vars(importlib.import_module(f"{pkg}.models"))
    except ModuleNotFoundError:
        return {}
    except Exception:  # pragma: no cover - a broken models module fails elsewhere, loudly
        logger.debug("Could not import %s.models for %s", pkg, code, exc_info=True)
        return {}


def module_tables(mod: ModuleBase) -> list[Any]:
    """Tables of the ``MultiTenantMixin`` models in the module's ``models``."""
    seen: dict[str, Any] = {}
    for value in import_models(mod, "SM024").values():
        table = getattr(value, "__table__", None)
        if (
            isinstance(value, type)
            and table is not None
            and hasattr(table, "columns")
            and _is_tenant_scoped(value)
        ):
            seen.setdefault(table.name, table)
    return list(seen.values())


def check_tenant_resolver(*, multi_tenant: bool, resolver: object | None) -> list[Diagnostic]:
    """SM025: strict tenancy with nothing but the legacy claim path to feed it.

    Without a resolver ``TenantMiddleware`` binds only the principal's
    ``tenant_id`` claim (or, for anonymous requests, the tenant header). Most
    providers set no such claim, so every tenant-scoped query fails closed with
    ``MissingTenantError``. Needs the built app, so it runs at boot (after the
    module registrations), not from the ``make doctor`` CLI.
    """
    if not multi_tenant or resolver is not None:
        return []
    return [
        Diagnostic(
            level=DiagnosticLevel.WARNING,
            code="SM025",
            message=(
                "multi_tenant is on but no module registered app.state.tenant_resolver — "
                "only the principal's tenant_id claim can bind a tenant"
            ),
            module_name="<host>",
            suggestion=(
                "Install the 'tenants' module (or register your own async "
                "(Request) -> str | None resolver on app.state.tenant_resolver)"
            ),
        )
    ]


__all__ = [
    "check_tenant_resolver",
    "check_tenant_unique_keys",
    "import_models",
    "module_tables",
]
