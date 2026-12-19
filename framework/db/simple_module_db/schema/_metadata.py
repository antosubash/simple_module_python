"""Shared module model-import, metadata-merge, and cross-module FK helpers."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from simple_module_core import ModuleBase
from simple_module_core.modules.discovery import get_module_package_name, to_snake_case
from sqlalchemy import MetaData, Table
from sqlalchemy.exc import NoReferencedColumnError

from simple_module_db.models.base import all_module_bases

logger = logging.getLogger(__name__)


def _participating_base_names(modules: Sequence[ModuleBase]) -> set[str]:
    from simple_module_db.engine.leases import LEASE_METADATA_NAME
    from simple_module_db.queries.stored_settings import SETTINGS_METADATA_NAME

    names = {LEASE_METADATA_NAME, SETTINGS_METADATA_NAME}
    for mod in modules:
        pkg = get_module_package_name(mod)
        names.add(pkg.lower())
        names.add(pkg.replace(".", "_").lower())
        names.add(to_snake_case(mod.meta.name).lower())
    return names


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

    When ``modules`` is given (and ``bases`` is not), ``NoReferencedColumnError``
    on non-participating/disabled bases already present in ``all_module_bases``
    is logged and skipped without mutating the FK, while participating module
    bases still raise loudly.
    """
    target_bases = list(all_module_bases) if bases is None else list(bases)
    strict_names = (
        _participating_base_names(modules) if bases is None and modules is not None else None
    )
    tables_by_key: dict[str, Table] | None = None
    for base in target_bases:
        is_strict = strict_names is None or getattr(base, "__module_name__", None) in strict_names
        for table in base.metadata.tables.values():
            for fk in table.foreign_keys:
                if not isinstance(fk._colspec, str):
                    continue
                parenttable, tablekey, _colname = fk._resolve_col_tokens()
                if tablekey in parenttable.metadata:
                    continue
                if tables_by_key is None:
                    tables_by_key = {
                        key: candidate
                        for candidate_base in target_bases
                        for key, candidate in candidate_base.metadata.tables.items()
                    }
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


def prepare_module_models(modules: Sequence[ModuleBase]) -> None:
    """Import every enabled module's models and bind cross-module foreign keys."""
    import_module_models(modules)
    resolve_cross_module_foreign_keys(modules=modules)


def merge_module_metadata(bases: Iterable[Any] | None = None) -> MetaData:
    """Copy tables from all module bases into a single :class:`MetaData`."""
    target_bases = all_module_bases if bases is None else bases
    combined = MetaData()
    for base in target_bases:
        for table in base.metadata.tables.values():
            table.to_metadata(combined)
    return combined
