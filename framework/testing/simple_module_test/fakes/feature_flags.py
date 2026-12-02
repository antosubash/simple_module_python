"""Per-app feature flag override helper and fixture.

Wraps ``FeatureFlagRegistry.set_override`` with automatic restoration on exit
or fixture teardown, with zero dependency on ``modules/feature_flags``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from simple_module_core.web.feature_flags import (
    FeatureFlagDefinition,
    FeatureFlagRegistry,
    flag_name,
)


def _resolve_registry(target: Any) -> FeatureFlagRegistry:
    if isinstance(target, FeatureFlagRegistry):
        return target
    state = getattr(target, "state", None)
    sm = getattr(state, "sm", None)
    registry = getattr(sm, "feature_flags", None)
    if isinstance(registry, FeatureFlagRegistry):
        return registry
    raise TypeError(
        "Expected a FastAPI app with state.sm.feature_flags or a FeatureFlagRegistry, "
        f"got {type(target).__name__}"
    )


@dataclass
class _SavedOverride:
    name: str
    tenant_id: str | None
    prev: bool | None
    active: bool = True


def _restore_entries(registry: FeatureFlagRegistry, entries: list[_SavedOverride]) -> None:
    for entry in reversed(entries):
        if not entry.active:
            continue
        if entry.prev is None:
            registry.clear_override(entry.name, tenant_id=entry.tenant_id)
        else:
            registry.set_override(entry.name, entry.prev, tenant_id=entry.tenant_id)
        entry.active = False


class _FlagOverrideScope:
    """Context manager returned by calling :class:`FlagOverrides`."""

    def __init__(
        self,
        registry: FeatureFlagRegistry,
        entries: list[_SavedOverride],
    ) -> None:
        self._registry = registry
        self._entries = entries

    def __enter__(self) -> _FlagOverrideScope:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.restore()

    def restore(self) -> None:
        if self._entries:
            _restore_entries(self._registry, self._entries)
            self._entries.clear()


class FlagOverrides:
    """Scoped feature-flag overrides bound to one app's ``FeatureFlagRegistry``."""

    def __init__(self, target: Any) -> None:
        self._registry = _resolve_registry(target)
        self._saved: list[_SavedOverride] = []

    def _record_snapshot(self, name: str, tenant_id: str | None) -> _SavedOverride:
        prev = (
            self._registry.system_override(name)
            if tenant_id is None
            else self._registry.tenant_override(name, tenant_id)
        )
        entry = _SavedOverride(name=name, tenant_id=tenant_id, prev=prev)
        self._saved.append(entry)
        return entry

    def set(
        self,
        flag: FeatureFlagDefinition | str,
        enabled: bool,
        *,
        tenant_id: str | None = None,
    ) -> None:
        """Override *flag* for the rest of the test (or until :meth:`restore`)."""
        name = flag_name(flag)
        self._record_snapshot(name, tenant_id)
        self._registry.set_override(name, enabled, tenant_id=tenant_id)

    def clear(
        self,
        flag: FeatureFlagDefinition | str,
        *,
        tenant_id: str | None = None,
    ) -> None:
        """Clear any override on *flag* for the rest of the test."""
        name = flag_name(flag)
        self._record_snapshot(name, tenant_id)
        self._registry.clear_override(name, tenant_id=tenant_id)

    def __call__(
        self,
        flags: Mapping[FeatureFlagDefinition | str, bool]
        | FeatureFlagDefinition
        | str
        | None = None,
        enabled: bool | None = None,
        *,
        tenant_id: str | None = None,
        **named_flags: bool,
    ) -> _FlagOverrideScope:
        """Apply one or more overrides; use as a context manager to restore on exit.

        Supports::

            override_flags("beta_ui", True)
            override_flags(FLAG_BETA, True, tenant_id=tenant.id)
            override_flags({"beta.ui": True, "beta.api": False})
            override_flags(beta_ui=True)
            with override_flags("beta_ui", True):
                ...
        """
        entries: list[tuple[str, bool]] = []
        if isinstance(flags, (FeatureFlagDefinition, str)):
            if enabled is None:
                raise TypeError("enabled must be provided when passing a single flag")
            entries.append((flag_name(flags), enabled))
        elif flags is not None:
            if enabled is not None:
                raise TypeError("enabled cannot be combined with a mapping of flags")
            entries.extend((flag_name(k), v) for k, v in flags.items())
        elif enabled is not None:
            raise TypeError("flag must be provided when passing enabled")

        entries.extend((name, value) for name, value in named_flags.items())

        scope_entries: list[_SavedOverride] = []
        for name, value in entries:
            scope_entries.append(self._record_snapshot(name, tenant_id))
            self._registry.set_override(name, value, tenant_id=tenant_id)
        return _FlagOverrideScope(self._registry, scope_entries)

    def restore(self) -> None:
        """Restore every override touched through this helper."""
        if self._saved:
            _restore_entries(self._registry, self._saved)
            self._saved.clear()


@pytest.fixture
def override_flags(app: Any) -> Iterator[FlagOverrides]:
    """Per-app feature-flag override helper; restores all overrides on teardown."""
    helper = FlagOverrides(app)
    try:
        yield helper
    finally:
        helper.restore()


__all__ = ["FlagOverrides", "override_flags"]
