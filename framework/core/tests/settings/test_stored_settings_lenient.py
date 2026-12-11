"""Tests for fail-closed lenient settings hydration (#1404)."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import Field, PrivateAttr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from simple_module_core.settings.settings_base import DbBackedSettings
from simple_module_core.settings.settings_hydrate import build_settings
from simple_module_core.settings.stored_settings import (
    construct_leniently,
    field_error,
    lenient_dropped_fields,
)


class _PlainSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    limit: int = 10
    restrict: bool = False
    _dropped: dict[str, str] = PrivateAttr(default_factory=dict)

    @field_validator("limit")
    @classmethod
    def _positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be positive")
        return value

    def on_lenient_drop(self, dropped: Mapping[str, str]) -> None:
        self._dropped = dict(dropped)


class _HardenedSettings(DbBackedSettings):
    enabled: bool = True
    allowed_hosts: list[str] = Field(default_factory=list)
    require_pinned_host: bool = False
    normal_label: str = "default"
    _failed_closed: tuple[str, ...] = PrivateAttr(default=())

    @field_validator("allowed_hosts")
    @classmethod
    def _valid_hosts(cls, value: list[str]) -> list[str]:
        if any(" " in host for host in value):
            raise ValueError("host must not contain spaces")
        return value

    @model_validator(mode="after")
    def _require_hosts_when_strict(self) -> _HardenedSettings:
        if self.require_pinned_host and not self.allowed_hosts:
            raise field_error(
                type(self),
                "require_pinned_host",
                "missing_pinned_host",
                "require_pinned_host needs at least one allowed host",
                value=True,
                related=["allowed_hosts"],
            )
        return self

    def on_lenient_drop(self, dropped: Mapping[str, str]) -> None:
        super().on_lenient_drop(dropped)
        restricted = tuple(
            sorted(name for name in dropped if name in {"allowed_hosts", "require_pinned_host"})
        )
        if restricted:
            self._failed_closed = restricted
            self.enabled = False


def test_construct_leniently_does_not_call_hook_when_all_fields_validate() -> None:
    cfg = construct_leniently(
        _HardenedSettings,
        {"allowed_hosts": ["example.com"], "require_pinned_host": True, "normal_label": "ok"},
    )
    assert cfg.enabled is True
    assert cfg.require_pinned_host is True
    assert cfg._failed_closed == ()
    assert lenient_dropped_fields(cfg) == {}


def test_construct_leniently_calls_hook_on_cross_field_drop_and_fails_closed() -> None:
    cfg = construct_leniently(
        _HardenedSettings,
        {"allowed_hosts": [], "require_pinned_host": True, "normal_label": "kept"},
    )
    assert cfg.normal_label == "kept"
    assert cfg.require_pinned_host is False
    assert cfg._failed_closed == ("require_pinned_host",)
    assert cfg.enabled is False
    assert lenient_dropped_fields(cfg) == {"require_pinned_host": "missing_pinned_host"}


def test_construct_leniently_collects_multi_pass_drops() -> None:
    # Pass 1 drops allowed_hosts (field validator);
    # Pass 2 drops require_pinned_host (model validator).
    cfg = construct_leniently(
        _HardenedSettings,
        {"allowed_hosts": ["bad host"], "require_pinned_host": True},
    )
    assert cfg._failed_closed == ("allowed_hosts", "require_pinned_host")
    assert cfg.enabled is False


def test_construct_leniently_ignores_hook_on_plain_base_settings() -> None:
    cfg = construct_leniently(_PlainSettings, {"limit": 0, "restrict": True})
    assert cfg.limit == 10
    assert cfg.restrict is True
    assert cfg._dropped == {}
    assert lenient_dropped_fields(cfg) == {}


def test_build_settings_forwards_parse_failures_to_hook() -> None:
    cfg = build_settings(
        _HardenedSettings,
        {
            "allowed_hosts": ("not-valid-json", "json"),
            "normal_label": ("kept", "string"),
        },
        lenient=True,
    )
    assert cfg.normal_label == "kept"
    assert cfg._failed_closed == ("allowed_hosts",)
    assert cfg.enabled is False


def test_normal_field_failure_keeps_unrelated_security_feature_enabled() -> None:
    cfg = build_settings(
        _HardenedSettings,
        {
            "allowed_hosts": ('["example.com"]', "json"),
            "require_pinned_host": ("true", "bool"),
            "normal_label": ("not-a-bool", "bool"),
        },
        lenient=True,
    )
    assert cfg.enabled is True
    assert cfg.require_pinned_host is True
    assert cfg._failed_closed == ()
    assert lenient_dropped_fields(cfg) == {"normal_label": "parse_bool"}
