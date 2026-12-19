"""Locate optional conventional modules without hiding broken imports."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from importlib.machinery import ModuleSpec
from importlib.util import find_spec
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

SM_MIGRATION_TARGET_MODULE_ENV = "SM_MIGRATION_TARGET_MODULE"


def to_snake_case(name: str) -> str:
    """Convert a module or feature name to a snake_case branch/package label.

    Keep in step with ``simple_module_cli.scaffold.case.to_snake_case`` (which
    remains standalone so scaffolding requires no framework dependencies).
    """
    s = re.sub(r"[\s\-]+", "_", name)
    s = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", s)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    s = re.sub(r"_+", "_", s)
    return s.lower()


def module_package_labels(module: ModuleBase) -> tuple[str, set[str]]:
    """Return ``(package_name, {package_name, dotted_to_underscored})``."""
    pkg = get_module_package_name(module)
    return pkg, {pkg, pkg.replace(".", "_")}


def resolve_target_module(
    target_label: str,
    modules: Sequence[ModuleBase],
) -> ModuleBase | None:
    """Resolve ``target_label`` uniquely: exact package > normalized package > metadata name."""
    tiers = (
        [mod for mod in modules if get_module_package_name(mod) == target_label],
        [mod for mod in modules if get_module_package_name(mod).replace(".", "_") == target_label],
        [mod for mod in modules if to_snake_case(mod.meta.name) == target_label],
    )
    for matches in tiers:
        if len(matches) > 1:
            names = ", ".join(mod.meta.name for mod in matches)
            raise ValueError(f"Ambiguous migration target {target_label!r}: matches {names}")
        if len(matches) == 1:
            return matches[0]
    return None


def resolve_dependency_branch_label(
    dep_mod: ModuleBase,
    dep_name: str,
    modules: Sequence[ModuleBase],
    existing_labels: set[str],
    *,
    exclude_label: str,
) -> str | None:
    """Return the unique existing Alembic branch label owned by ``dep_mod``."""
    dep_pkg = get_module_package_name(dep_mod)
    dep_alias = dep_pkg.replace(".", "_")
    dep_meta = to_snake_case(dep_mod.meta.name)
    raw_candidates = ({dep_pkg, dep_alias, dep_meta} & existing_labels) - {exclude_label}

    candidates: set[str] = set()
    ambiguous_error: ValueError | None = None
    for cand in sorted(raw_candidates):
        try:
            owner = resolve_target_module(cand, modules)
        except ValueError as exc:
            if ambiguous_error is None:
                ambiguous_error = ValueError(
                    f"Ambiguous migration branch label {cand!r} for dependency {dep_name!r}: {exc}"
                )
            continue
        if owner is dep_mod:
            candidates.add(cand)
        elif cand == dep_alias and dep_alias != dep_pkg and ambiguous_error is None:
            ambiguous_error = ValueError(
                f"Ambiguous migration branch label {dep_alias!r} for dependency {dep_name!r}: "
                f"collides with another installed module"
            )
    if len(candidates) > 1:
        raise ValueError(
            f"Ambiguous migration branch labels for dependency {dep_name!r}: "
            f"{', '.join(sorted(candidates))}"
        )
    if len(candidates) == 1:
        return next(iter(candidates))
    if ambiguous_error is not None:
        raise ambiguous_error
    return None


def get_module_package_name(module: ModuleBase | str) -> str:
    """Return the parent package of a class's defining module or its import name."""
    name = module if isinstance(module, str) else type(module).__module__
    return name.rpartition(".")[0] or name


def package_spec(package: str) -> ModuleSpec | None:
    """Inline modules have no spec and cannot contribute conventional files."""
    if package in sys.modules and getattr(sys.modules[package], "__spec__", None) is None:
        return None
    return find_spec(package)


def has_conventional_module(package: str, suffix: str) -> bool:
    parts = f"{package}.{suffix}".split(".")
    # Inspect parents first: find_spec(child) raises when a parent is a plain module.
    for length in range(1, len(parts)):
        spec = package_spec(".".join(parts[:length]))
        if spec is None or spec.submodule_search_locations is None:
            return False
    return find_spec(".".join(parts)) is not None
