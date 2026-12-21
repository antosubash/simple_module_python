"""Module-scoped autogenerate support for ``smpy migrations new``."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager

import typer


@contextmanager
def scoped_env(key: str, value: str) -> Generator[None]:
    previous = os.environ.get(key)
    os.environ[key] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous


def target_module_env_var() -> str:
    try:
        from simple_module_core.modules.discovery import SM_MIGRATION_TARGET_MODULE_ENV
    except ImportError:
        return "SM_MIGRATION_TARGET_MODULE"
    return SM_MIGRATION_TARGET_MODULE_ENV


def module_depends_on_labels(label: str, existing_labels: set[str]) -> list[str]:
    """Return sorted existing branch labels that ``label``'s module depends on."""
    try:
        from simple_module_core.modules.discovery import (
            discover_modules,
            resolve_dependency_branch_label,
            resolve_target_module,
        )
        from simple_module_core.modules.discovery import (
            to_snake_case as core_to_snake_case,
        )
    except ImportError:
        return []
    try:
        modules = discover_modules(strict=True)
        mod = resolve_target_module(label, modules)
    except Exception as exc:
        raise typer.BadParameter(
            f"Failed to discover modules while resolving migration dependencies: {exc}"
        ) from exc

    if mod is None:
        return []

    by_name = {candidate.meta.name: candidate for candidate in modules}
    deps: set[str] = set()
    for dep in mod.meta.depends_on:
        dep_norm = core_to_snake_case(dep)
        try:
            dep_mod = by_name.get(dep) or resolve_target_module(dep_norm, modules)
            if dep_mod is None:
                if dep_norm != label and dep_norm in existing_labels:
                    deps.add(dep_norm)
                continue
            resolved = resolve_dependency_branch_label(
                dep_mod,
                dep,
                modules,
                existing_labels,
                exclude_label=label,
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        if resolved is not None:
            deps.add(resolved)
    return sorted(deps)
