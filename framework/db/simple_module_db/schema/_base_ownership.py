"""Shared tiered module-base ownership resolution for migrations and runtime FK binding."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from simple_module_core import ModuleBase
from simple_module_core.modules.discovery import module_package_labels, to_snake_case


def _base_has_tables(base: Any, table_filter: set[str] | None) -> bool:
    if not base.metadata.tables:
        return False
    if table_filter is None:
        return True
    return any(key in table_filter for key in base.metadata.tables)


def _base_owned_by_package(base: Any, pkg: str) -> bool:
    owners: set[str] = getattr(base, "_sm_owner_modules", set())
    if not owners:
        return False
    prefix = f"{pkg}."
    return any(owner == pkg or owner.startswith(prefix) for owner in owners)


def _meta_label(mod: Any) -> str | None:
    name = getattr(getattr(mod, "meta", None), "name", None)
    return to_snake_case(name).lower() if isinstance(name, str) and name else None


def select_module_bases(
    mod: ModuleBase,
    bases: Sequence[Any],
    modules: Sequence[ModuleBase],
    *,
    table_filter: set[str] | None = None,
    raise_on_collision: bool = False,
    verify_alias_owner: bool = True,
) -> list[Any]:
    """Select populated bases owned by ``mod`` with exact > flat > metadata precedence."""
    populated_by_name: dict[str, list[Any]] = {}
    for base in bases:
        mod_name = getattr(base, "__module_name__", None)
        if mod_name is not None and _base_has_tables(base, table_filter):
            populated_by_name.setdefault(mod_name.lower(), []).append(base)

    pkg, _ = module_package_labels(mod)
    pkg_l = pkg.lower()
    exact = populated_by_name.get(pkg_l)
    if exact:
        return list(exact)

    other_pkg_labels = {
        lbl.lower()
        for other in modules
        if other is not mod
        for lbl in module_package_labels(other)[1]
    }
    other_meta_labels = {
        label for other in modules if other is not mod if (label := _meta_label(other)) is not None
    }
    tiers: list[tuple[str, set[str]]] = [(pkg.replace(".", "_").lower(), other_pkg_labels)]
    meta_label = _meta_label(mod)
    if meta_label is not None:
        tiers.append((meta_label, other_pkg_labels | other_meta_labels))
    collision: str | None = None
    for alias, owned_by_other in tiers:
        matched = populated_by_name.get(alias)
        if alias in owned_by_other:
            if matched and collision is None:
                collision = alias
            continue
        if not matched:
            continue
        if verify_alias_owner:
            matched = [base for base in matched if _base_owned_by_package(base, pkg)]
            if not matched:
                continue
        return list(matched)
    if raise_on_collision and collision is not None:
        mod_label = getattr(getattr(mod, "meta", None), "name", pkg)
        raise ValueError(
            f"Ambiguous migration table ownership for {mod_label!r}: "
            f"alias {collision!r} collides with another installed module"
        )
    return []


def participating_bases(
    modules: Sequence[ModuleBase],
    target_bases: Sequence[Any],
) -> set[Any]:
    """Return framework-owned bases plus every enabled module's owned bases."""
    from simple_module_db.engine.leases import LEASE_METADATA_NAME
    from simple_module_db.queries.stored_settings import SETTINGS_METADATA_NAME

    fw_names = {LEASE_METADATA_NAME.lower(), SETTINGS_METADATA_NAME.lower()}
    selected: set[Any] = {
        base
        for base in target_bases
        if (getattr(base, "__module_name__", None) or "").lower() in fw_names
    }
    for mod in modules:
        selected.update(select_module_bases(mod, target_bases, modules))
    return selected


def build_target_tables(
    target_bases: Sequence[Any],
    strict_bases: set[Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(strict_tables, fallback_tables)`` with duplicate strict detection."""
    if strict_bases is None:
        ordered_other: Sequence[Any] = ()
        ordered_strict: Sequence[Any] = target_bases
    else:
        ordered_other = [base for base in target_bases if base not in strict_bases]
        ordered_strict = [base for base in target_bases if base in strict_bases]

    fallback_tables: dict[str, Any] = {
        key: candidate for base in ordered_other for key, candidate in base.metadata.tables.items()
    }
    strict_tables: dict[str, Any] = {}
    for base in ordered_strict:
        for key, candidate in base.metadata.tables.items():
            existing = strict_tables.get(key)
            if existing is not None and existing is not candidate:
                raise ValueError(
                    f"Ambiguous target table '{key}' defined by multiple participating module bases"
                )
            strict_tables[key] = candidate
    return strict_tables, fallback_tables
