"""Curated provider discovery, allowlist loading, gating, and mounting."""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterable, Sequence
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click

from simple_module_remote.curated.provider import (
    CuratedContext,
    CuratedError,
    CuratedProvider,
    HiddenProvider,
)
from simple_module_remote.generate.naming import group_name
from simple_module_remote.generate.operations import parse_operations

if TYPE_CHECKING:
    from simple_module_remote.commands.runtime import AppState

__all__ = [
    "ENTRY_POINT_GROUP",
    "apply_curated_providers",
    "builtin_providers",
    "load_allowlist",
    "load_providers",
]

ENTRY_POINT_GROUP = "simple_module_remote.commands"


def builtin_providers() -> tuple[CuratedProvider, ...]:
    """The first-party curated command providers shipped with ``simple_module_remote``."""
    from simple_module_remote.curated.settings import settings_provider
    from simple_module_remote.curated.tenants import tenants_provider
    from simple_module_remote.curated.users import users_provider

    return (users_provider(), settings_provider(), tenants_provider())


def load_allowlist(defaults_path: Path | None) -> tuple[str, ...]:
    """Read ``[curated] providers = [...]`` from ``defaults.toml`` (never user config)."""
    if defaults_path is None or not defaults_path.is_file():
        return ()
    try:
        data = tomllib.loads(defaults_path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise CuratedError(f"cannot read defaults {defaults_path}: {exc}") from exc
    section = data.get("curated")
    if section is None:
        return ()
    if not isinstance(section, dict):
        raise CuratedError("[curated] in defaults.toml must be a table")
    raw = section.get("providers", [])
    if not isinstance(raw, list) or not all(isinstance(item, str) and item.strip() for item in raw):
        raise CuratedError("[curated] providers in defaults.toml must be a list of non-empty names")
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw:
        if item in seen:
            raise CuratedError(f"duplicate curated provider {item!r} in defaults.toml")
        seen.add(item)
        ordered.append(item)
    return tuple(ordered)


def _select_entry_points(
    entry_points_fn: Callable[..., Any] | None = None,
) -> list[EntryPoint]:
    fn = entry_points_fn or entry_points
    return list(fn(group=ENTRY_POINT_GROUP))


def _resolve_provider(ep: EntryPoint) -> CuratedProvider:
    loaded = ep.load()
    descriptor = (
        loaded() if callable(loaded) and not isinstance(loaded, CuratedProvider) else loaded
    )
    if not isinstance(descriptor, CuratedProvider):
        raise CuratedError(
            f"curated provider {ep.name!r} did not return a CuratedProvider descriptor"
        )
    return descriptor


def load_providers(
    defaults_path: Path | None,
    *,
    builtins: Sequence[CuratedProvider] = (),
    entry_points_fn: Callable[..., Any] | None = None,
) -> list[CuratedProvider]:
    """Return built-in providers plus allowlisted third-party providers from ``defaults.toml``."""
    providers: list[CuratedProvider] = []
    seen_names: set[str] = set()
    for provider in builtins:
        if provider.name in seen_names:
            raise CuratedError(f"duplicate curated provider name {provider.name!r}")
        seen_names.add(provider.name)
        providers.append(provider)

    allowlist = load_allowlist(defaults_path)
    if not allowlist:
        return providers

    by_ep_name: dict[str, list[EntryPoint]] = {}
    for ep in _select_entry_points(entry_points_fn):
        by_ep_name.setdefault(ep.name, []).append(ep)

    for name in allowlist:
        matches = by_ep_name.get(name, [])
        if not matches:
            raise CuratedError(
                f"curated provider {name!r} listed in defaults.toml is not installed "
                f"(entry point group {ENTRY_POINT_GROUP!r})"
            )
        if len(matches) > 1:
            raise CuratedError(
                f"duplicate curated provider entry point {name!r} in {ENTRY_POINT_GROUP!r}"
            )
        descriptor = _resolve_provider(matches[0])
        if descriptor.name in seen_names:
            raise CuratedError(f"duplicate curated provider name {descriptor.name!r}")
        seen_names.add(descriptor.name)
        providers.append(descriptor)
    return providers


def _clone_group(group: click.Group) -> click.Group:
    cloned = click.Group(group.name, help=group.help, short_help=group.short_help)
    for cmd_name, cmd in group.commands.items():
        cloned.add_command(cmd, name=cmd_name)
    return cloned


def _with_attribution(cmd: click.Command, provider_name: str) -> None:
    note = f"Provider: {provider_name}"
    if not cmd.help:
        cmd.help = note
    elif note not in cmd.help:
        cmd.help = f"{cmd.help.rstrip()}\n\n{note}"


def apply_curated_providers(
    generated_groups: Iterable[click.Group],
    schema: dict,
    providers: Sequence[CuratedProvider],
    state: AppState,
) -> tuple[list[click.Group], list[HiddenProvider]]:
    """Mount eligible curated providers onto shallow copies of ``generated_groups``.

    ``generated_groups`` are never mutated so ``raw`` keeps the pure generated commands.
    """
    top_groups = [_clone_group(g) for g in generated_groups]
    group_by_name = {g.name: g for g in top_groups if g.name}

    all_ops = parse_operations(schema)
    all_by_id = {op.operation_id: op for op in all_ops}
    token_by_id = {op.operation_id: op for op in all_ops if op.token_capable}

    hidden: list[HiddenProvider] = []
    claimed: dict[tuple[str, str], str] = {}

    for provider in providers:
        tag_group = group_name(provider.tag)
        target = group_by_name.get(tag_group)
        if target is None:
            hidden.append(
                HiddenProvider(
                    provider.name,
                    tag_group,
                    f"tag {tag_group!r} is not present in the active schema",
                )
            )
            continue

        missing = [op_id for op_id in provider.required_operations if op_id not in all_by_id]
        non_token = [
            op_id
            for op_id in provider.required_operations
            if op_id in all_by_id and op_id not in token_by_id
        ]
        if missing or non_token:
            parts: list[str] = []
            if missing:
                parts.append(f"missing operations: {', '.join(missing)}")
            if non_token:
                parts.append(f"operations not token-capable: {', '.join(non_token)}")
            hidden.append(HiddenProvider(provider.name, tag_group, "; ".join(parts)))
            continue

        staging = click.Group(tag_group)
        curated_ctx = CuratedContext(state, token_by_id, provider_name=provider.name)
        provider.register(staging, curated_ctx)

        for cmd_name, cmd in staging.commands.items():
            key = (tag_group, cmd_name)
            if key in claimed:
                raise CuratedError(
                    f"duplicate curated command '{tag_group} {cmd_name}' "
                    f"(providers {claimed[key]!r} and {provider.name!r})"
                )
            claimed[key] = provider.name
            _with_attribution(cmd, provider.name)
            target.add_command(cmd, name=cmd_name)

    return top_groups, hidden
