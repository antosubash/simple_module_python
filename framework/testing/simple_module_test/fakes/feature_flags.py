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

_FlagKey = tuple[str, str | None]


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
class _FlagChange:
    key: _FlagKey
    value: bool | None
    active: bool = True


class _FlagOverrideScope:
    """Context manager returned by calling :class:`FlagOverrides`."""

    def __init__(self, owner: FlagOverrides, changes: list[_FlagChange]) -> None:
        self._owner = owner
        self._changes = changes

    def __enter__(self) -> _FlagOverrideScope:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.restore()

    def restore(self) -> None:
        if self._changes:
            self._owner._deactivate(self._changes)
            self._changes.clear()


class FlagOverrides:
    """Scoped feature-flag overrides bound to one app's ``FeatureFlagRegistry``."""

    def __init__(self, target: Any) -> None:
        self._registry = _resolve_registry(target)
        self._originals: dict[_FlagKey, bool | None] = {}
        self._changes: list[_FlagChange] = []

    def _apply_value(self, key: _FlagKey, value: bool | None) -> None:
        name, tenant_id = key
        if value is None:
            self._registry.clear_override(name, tenant_id=tenant_id)
        else:
            self._registry.set_override(name, value, tenant_id=tenant_id)

    def _record_change(self, name: str, tenant_id: str | None, value: bool | None) -> _FlagChange:
        key: _FlagKey = (name, tenant_id)
        if key not in self._originals:
            self._originals[key] = (
                self._registry.system_override(name)
                if tenant_id is None
                else self._registry.tenant_override(name, tenant_id)
            )
        change = _FlagChange(key=key, value=value)
        self._changes.append(change)
        self._apply_value(key, value)
        return change

    def _deactivate(self, changes: list[_FlagChange]) -> None:
        affected: list[_FlagKey] = []
        seen: set[_FlagKey] = set()
        for change in changes:
            if not change.active:
                continue
            change.active = False
            if change.key not in seen:
                seen.add(change.key)
                affected.append(change.key)
        if not affected:
            return
        self._changes = [c for c in self._changes if c.active]
        for key in affected:
            latest = next((c for c in reversed(self._changes) if c.key == key), None)
            if latest is not None:
                self._apply_value(key, latest.value)
            elif key in self._originals:
                self._apply_value(key, self._originals.pop(key))

    def set(
        self,
        flag: FeatureFlagDefinition | str,
        enabled: bool,
        *,
        tenant_id: str | None = None,
    ) -> None:
        """Override *flag* for the rest of the test (or until :meth:`restore`)."""
        self._record_change(flag_name(flag), tenant_id, enabled)

    def clear(
        self,
        flag: FeatureFlagDefinition | str,
        *,
        tenant_id: str | None = None,
    ) -> None:
        """Clear any override on *flag* for the rest of the test."""
        self._record_change(flag_name(flag), tenant_id, None)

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

        scope_changes = [self._record_change(name, tenant_id, value) for name, value in entries]
        return _FlagOverrideScope(self, scope_changes)

    def restore(self) -> None:
        """Restore every override touched through this helper."""
        if self._changes:
            self._deactivate(list(self._changes))


@pytest.fixture
def override_flags(app: Any) -> Iterator[FlagOverrides]:
    """Per-app feature-flag override helper; restores all overrides on teardown."""
    helper = FlagOverrides(app)
    try:
        yield helper
    finally:
        helper.restore()


__all__ = ["FlagOverrides", "override_flags"]
