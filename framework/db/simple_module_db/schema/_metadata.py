"""Shared module model-import, metadata-merge, and cross-module FK helpers."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from simple_module_core import ModuleBase
from simple_module_core.modules.discovery import (
    get_module_package_name,
    module_package_labels,
    to_snake_case,
)
from sqlalchemy import MetaData, Table
from sqlalchemy.exc import NoReferencedColumnError

from simple_module_db.models.base import all_module_bases

logger = logging.getLogger(__name__)


def _participating_bases(
    modules: Sequence[ModuleBase],
    target_bases: Sequence[Any],
) -> set[Any]:
    """Match framework-owned bases and enabled modules' bases with tiered precedence."""
    from simple_module_db.engine.leases import LEASE_METADATA_NAME
    from simple_module_db.queries.stored_settings import SETTINGS_METADATA_NAME

    by_name: dict[str, list[Any]] = {}
    for base in target_bases:
        mod_name = getattr(base, "__module_name__", None)
        if mod_name is not None:
            by_name.setdefault(mod_name.lower(), []).append(base)

    selected: set[Any] = set()
    for fw_name in (LEASE_METADATA_NAME, SETTINGS_METADATA_NAME):
        selected.update(by_name.get(fw_name.lower(), ()))

    for mod in modules:
        pkg, _ = module_package_labels(mod)
        pkg_l = pkg.lower()
        exact = by_name.get(pkg_l)
        if exact:
            selected.update(exact)
            continue

        other_pkg_labels = {
            lbl.lower()
            for other in modules
            if other is not mod
            for lbl in module_package_labels(other)[1]
        }
        other_meta_labels = {
            to_snake_case(other.meta.name).lower() for other in modules if other is not mod
        }
        tiers = (
            (pkg.replace(".", "_").lower(), other_pkg_labels),
            (to_snake_case(mod.meta.name).lower(), other_pkg_labels | other_meta_labels),
        )
        for alias, owned_by_other in tiers:
            if alias in owned_by_other:
                continue
            matched = by_name.get(alias)
            if matched:
                selected.update(matched)
                break
    return selected


def _build_target_tables(
    target_bases: Sequence[Any],
    strict_bases: set[Any] | None,
) -> dict[str, Table]:
    """Build table lookup giving participating bases precedence over unrelated bases."""
    if strict_bases is None:
        ordered_other: Sequence[Any] = ()
        ordered_strict: Sequence[Any] = target_bases
    else:
        ordered_other = [base for base in target_bases if base not in strict_bases]
        ordered_strict = [base for base in target_bases if base in strict_bases]

    tables_by_key: dict[str, Table] = {
        key: candidate for base in ordered_other for key, candidate in base.metadata.tables.items()
    }
    strict_owners: dict[str, Table] = {}
    for base in ordered_strict:
        for key, candidate in base.metadata.tables.items():
            existing = strict_owners.get(key)
            if existing is not None and existing is not candidate:
                raise ValueError(
                    f"Ambiguous target table '{key}' defined by multiple participating module bases"
                )
            strict_owners[key] = candidate
            tables_by_key[key] = candidate
    return tables_by_key


def import_module_models(
    modules: Sequence[ModuleBase],
    *,
    import_module: Callable[[str], Any] = importlib.import_module,
    get_package_name: Callable[[ModuleBase], str] = get_module_package_name,
) -> None:
    """Import framework-owned tables and every module's ``<pkg>.models`` submodule.

    Missing ``<pkg>.models`` modules are skipped; ``ModuleNotFoundError`` raised
    by broken imports inside an existing ``models`` module is re-raised.
    """
    # Framework-owned tables, plugin or not: settings_setting (#500), sm_lease (#539).
    import simple_module_db.engine.leases
    import simple_module_db.queries.stored_settings  # noqa: F401

    for mod in modules:
        pkg = get_package_name(mod)
        models_module = f"{pkg}.models"
        try:
            import_module(models_module)
        except ModuleNotFoundError as exc:
            if exc.name is None or not (
                exc.name == models_module or models_module.startswith(f"{exc.name}.")
            ):
                raise
            logger.debug("No models submodule for module '%s' (pkg=%s)", mod.meta.name, pkg)


def resolve_cross_module_foreign_keys(
    bases: Iterable[Any] | None = None,
    *,
    modules: Sequence[ModuleBase] | None = None,
) -> None:
    """Link unresolved string FKs across per-module bases without merging ownership.

    Each module owns its own ``MetaData``, so a ``ForeignKey('other_table.id')``
    remains unresolvable for ORM topological sorting unless bound to the target
    ``Column`` in the owning module's ``MetaData``. Binding the resolved column
    keeps each ``base.metadata.tables`` restricted to that module's tables.

    When ``modules`` is given (and ``bases`` is not), participating bases take
    precedence over unrelated/disabled bases in ``all_module_bases``, and
    ``NoReferencedColumnError`` on non-participating bases is logged and skipped
    without mutating the FK while participating bases still raise loudly.
    """
    target_bases = list(all_module_bases) if bases is None else list(bases)
    strict_bases = (
        _participating_bases(modules, target_bases)
        if bases is None and modules is not None
        else None
    )
    tables_by_key: dict[str, Table] | None = None
    for base in target_bases:
        is_strict = strict_bases is None or base in strict_bases
        for table in base.metadata.tables.values():
            for fk in table.foreign_keys:
                if not isinstance(fk._colspec, str):
                    continue
                try:
                    if fk._resolve_column(raiseerr=False) is not None:
                        continue
                except NoReferencedColumnError:
                    if is_strict:
                        raise
                    logger.warning(
                        "Skipping invalid foreign key '%s' on non-participating table '%s'",
                        fk._colspec,
                        table.name,
                    )
                    continue
                if tables_by_key is None:
                    tables_by_key = _build_target_tables(target_bases, strict_bases)
                _parenttable, tablekey, _colname = fk._resolve_col_tokens()
                target_table = tables_by_key.get(tablekey)
                if target_table is None:
                    continue
                try:
                    fk._set_remote_table(target_table)
                    col = fk.column
                except NoReferencedColumnError:
                    if is_strict:
                        raise
                    logger.warning(
                        "Skipping unresolved foreign key '%s' on non-participating table '%s' "
                        "(missing column on '%s')",
                        fk._colspec,
                        table.name,
                        target_table.name,
                    )
                    continue
                fk._colspec = col
                fk._table_column = col


def schema_fk_snapshot() -> tuple[tuple[int, tuple[tuple[int, int], ...]], ...]:
    """Return a lightweight fingerprint of registered bases, tables, and FK counts."""
    return tuple(
        (id(base), tuple((id(t), len(t.foreign_keys)) for t in base.metadata.tables.values()))
        for base in all_module_bases
    )


def resolve_foreign_keys_if_changed(
    state: Any,
    modules: Sequence[ModuleBase] | None = None,
) -> bool:
    """Resolve cross-module FKs only when registered metadata changed since last run."""
    snapshot = schema_fk_snapshot()
    if getattr(state, "_fk_resolution_snapshot", None) == snapshot:
        return False
    resolve_cross_module_foreign_keys(modules=modules)
    state._fk_resolution_snapshot = schema_fk_snapshot()
    return True


def prepare_module_models(modules: Sequence[ModuleBase], *, state: Any = None) -> None:
    """Import every enabled module's models and bind cross-module foreign keys."""
    import_module_models(modules)
    resolve_cross_module_foreign_keys(modules=modules)
    if state is not None:
        state._fk_resolution_snapshot = schema_fk_snapshot()


def merge_module_metadata(bases: Iterable[Any] | None = None) -> MetaData:
    """Copy tables from all module bases into a single :class:`MetaData`."""
    target_bases = all_module_bases if bases is None else bases
    combined = MetaData()
    for base in target_bases:
        for table in base.metadata.tables.values():
            table.to_metadata(combined)
    return combined
