"""Shared module model-import, metadata-merge, and cross-module FK helpers."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from simple_module_core import ModuleBase
from simple_module_core.modules.discovery import get_module_package_name
from sqlalchemy import MetaData, Table
from sqlalchemy.exc import NoReferencedColumnError
from sqlalchemy.types import NullType

from simple_module_db.models.base import all_module_bases
from simple_module_db.schema._base_ownership import (
    build_target_tables,
    participating_bases,
)
from simple_module_db.schema._base_ownership import (
    select_module_bases as select_module_bases,
)

logger = logging.getLogger(__name__)

_ORIG_COLSPEC_ATTR = "_sm_original_colspec"
_TARGET_TABLEKEY_ATTR = "_sm_target_tablekey"
_TARGET_COLNAME_ATTR = "_sm_target_colname"
_INFERRED_TYPE_ATTR = "_sm_inferred_type"

# Monotonic counter bumped whenever any FK binding is mutated across the process
# so per-app snapshot caches detect rebinding done by other app instances.
_fk_binding_generation: int = 0


def _reset_managed_fk(fk: Any, orig_colspec: str) -> None:
    fk._colspec = orig_colspec
    fk._table_column = None
    fk.__dict__.pop("column", None)
    fk.__dict__.pop("_column_tokens", None)
    if getattr(fk, _INFERRED_TYPE_ATTR, False):
        fk.parent.type = NullType()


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


def _bind_cross_module_fk(
    fk: Any,
    orig_colspec: str,
    table: Table,
    *,
    is_strict: bool,
    strict_tables: dict[str, Table],
    fallback_tables: dict[str, Table],
) -> None:
    """Bind or rebind a single cross-module FK against current target tables."""
    global _fk_binding_generation

    if isinstance(fk._colspec, str):
        _parenttable, tablekey, colname = fk._resolve_col_tokens()
    else:
        tablekey = getattr(fk, _TARGET_TABLEKEY_ATTR, None)
        if tablekey is None:
            return
        colname = getattr(fk, _TARGET_COLNAME_ATTR, None)

    if tablekey in strict_tables:
        target_table = strict_tables[tablekey]
        target_is_strict = True
    elif tablekey in fallback_tables:
        target_table = fallback_tables[tablekey]
        target_is_strict = False
    else:
        return

    # Validate the target column via SQLAlchemy's own lookup semantics (handles
    # table-only ForeignKey("parent") and link_to_name=True) BEFORE resetting any
    # existing binding so a failed rebind never corrupts a previously valid FK.
    try:
        target_col = fk._link_to_col_by_colstring(table, target_table, colname)
    except NoReferencedColumnError:
        if is_strict and target_is_strict:
            raise
        logger.warning(
            "Skipping unresolved foreign key '%s' on table '%s' (missing column on '%s')",
            orig_colspec,
            table.name,
            target_table.name,
        )
        return

    if not isinstance(fk._colspec, str) and fk._table_column is target_col:
        return

    if getattr(fk, _INFERRED_TYPE_ATTR, None) is None:
        setattr(fk, _INFERRED_TYPE_ATTR, bool(getattr(fk.parent.type, "_isnull", False)))

    if not isinstance(fk._colspec, str):
        _reset_managed_fk(fk, orig_colspec)

    fk._set_remote_table(target_table)
    col = fk.column
    setattr(fk, _ORIG_COLSPEC_ATTR, orig_colspec)
    setattr(fk, _TARGET_TABLEKEY_ATTR, tablekey)
    setattr(fk, _TARGET_COLNAME_ATTR, colname)
    fk._colspec = col
    fk._table_column = col
    _fk_binding_generation += 1


def _propagate_inferred_fk_types(target_bases: Sequence[Any]) -> None:
    """Propagate inferred FK column types across cross- and same-module chains."""
    inferred_fks: list[tuple[Any, Any]] = []
    for base in target_bases:
        for table in base.metadata.tables.values():
            for fk in table.foreign_keys:
                if not (
                    getattr(fk, _INFERRED_TYPE_ATTR, False)
                    or getattr(fk.parent.type, "_isnull", False)
                ):
                    continue
                target_col = fk._table_column
                if target_col is None:
                    try:
                        target_col = fk._resolve_column(raiseerr=False)
                    except NoReferencedColumnError:
                        continue
                if target_col is not None:
                    setattr(fk, _INFERRED_TYPE_ATTR, True)
                    inferred_fks.append((fk, target_col))
    for _ in range(len(inferred_fks)):
        changed = False
        for fk, target_col in inferred_fks:
            target_type = target_col.type
            if not getattr(target_type, "_isnull", False) and fk.parent.type is not target_type:
                fk.parent.type = target_type
                changed = True
        if not changed:
            break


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

    Resolver-managed FKs retain their original string specification so a later
    app enabling a different target table rebinds cleanly. When ``modules`` is
    given (and ``bases`` is not), participating bases take precedence over
    unrelated/disabled bases, and ``NoReferencedColumnError`` on non-participating
    sources or fallback targets is logged and skipped without mutating the FK.
    """
    target_bases = list(all_module_bases) if bases is None else list(bases)
    strict_bases = (
        participating_bases(modules, target_bases)
        if bases is None and modules is not None
        else None
    )
    table_maps: tuple[dict[str, Table], dict[str, Table]] | None = None
    for base in target_bases:
        is_strict = strict_bases is None or base in strict_bases
        for table in base.metadata.tables.values():
            for fk in table.foreign_keys:
                orig_colspec: str | None = (
                    fk._colspec
                    if isinstance(fk._colspec, str)
                    else getattr(fk, _ORIG_COLSPEC_ATTR, None)
                )
                if orig_colspec is None:
                    continue
                if isinstance(fk._colspec, str):
                    try:
                        if fk._resolve_column(raiseerr=False) is not None:
                            continue
                    except NoReferencedColumnError:
                        if is_strict:
                            raise
                        logger.warning(
                            "Skipping invalid foreign key '%s' on non-participating table '%s'",
                            orig_colspec,
                            table.name,
                        )
                        continue
                if table_maps is None:
                    table_maps = build_target_tables(target_bases, strict_bases)
                _bind_cross_module_fk(
                    fk,
                    orig_colspec,
                    table,
                    is_strict=is_strict,
                    strict_tables=table_maps[0],
                    fallback_tables=table_maps[1],
                )
    _propagate_inferred_fk_types(target_bases)


def _tables_fingerprint() -> tuple[tuple[int, tuple[tuple[int, int], ...]], ...]:
    return tuple(
        (id(base), tuple((id(t), len(t.foreign_keys)) for t in base.metadata.tables.values()))
        for base in all_module_bases
    )


def schema_fk_snapshot() -> tuple[int, tuple[tuple[int, tuple[tuple[int, int], ...]], ...]]:
    """Return a lightweight fingerprint of FK binding generation, bases, tables, and FK counts."""
    return (_fk_binding_generation, _tables_fingerprint())


def resolve_foreign_keys_if_changed(
    state: Any,
    modules: Sequence[ModuleBase] | None = None,
) -> bool:
    """Resolve cross-module FKs only when registered metadata or bindings changed."""
    tables_fp = _tables_fingerprint()
    if getattr(state, "_fk_resolution_snapshot", None) == (_fk_binding_generation, tables_fp):
        return False
    resolve_cross_module_foreign_keys(modules=modules)
    state._fk_resolution_snapshot = (_fk_binding_generation, tables_fp)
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
            saved: list[tuple[Any, Any, Any]] = []
            for fk in table.foreign_keys:
                if (
                    getattr(fk, _ORIG_COLSPEC_ATTR, None) is not None
                    and fk.constraint is not None
                    and fk.constraint.link_to_name
                    and fk._table_column is not None
                    and not isinstance(fk._colspec, str)
                ):
                    saved.append((fk, fk._colspec, fk._table_column))
                    target_col = fk._table_column
                    fk._colspec = f"{target_col.table.fullname}.{target_col.name}"
                    fk._table_column = None
            try:
                table.to_metadata(combined)
            finally:
                for fk, prev_colspec, prev_tc in saved:
                    fk._colspec, fk._table_column = prev_colspec, prev_tc
    return combined
