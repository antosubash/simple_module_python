"""Tests for build_test_app + the bundled pytest fixtures."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from fastapi import APIRouter, FastAPI
from pydantic_settings import BaseSettings
from simple_module_core import Event, ModuleBase, ModuleMeta
from simple_module_core.access.file_access import FileAccessPolicyRegistry
from simple_module_core.settings.module_settings import register_module_settings
from simple_module_hosting.config._settings_registration import (
    _POLICY_MODULES_ATTR,
    check_settings_registration,
)


@dataclass
class _PingSent(Event):
    target: str = ""


class _EchoModule(ModuleBase):
    """A toy module used to exercise build_test_app — defines a single GET /ping route."""

    meta = ModuleMeta(
        name="Echo",
        route_prefix="/api/echo",
        view_prefix="/echo",
        requires_framework=">=1.0,<2.0",
    )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        @api_router.get("/ping")
        async def ping() -> dict:
            return {"pong": True}


class _EchoSettings(BaseSettings):
    greeting: str = "hello"


class _EchoServices:
    def __init__(self, settings: _EchoSettings) -> None:
        self.settings = settings


class _SettingsEchoModule(_EchoModule):
    def register_settings(self, app: FastAPI) -> None:
        register_module_settings(
            app,
            "echo",
            _EchoSettings,
            lambda s: _EchoServices(settings=s),
        )


class _PingModule(ModuleBase):
    meta = ModuleMeta(
        name="Ping",
        route_prefix="/api/ping",
        view_prefix="/ping",
        requires_framework=">=1.0,<2.0",
    )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        @api_router.get("/check")
        async def check() -> dict:
            return {"ok": True}


class _BetaBaseModule(ModuleBase):
    meta = ModuleMeta(name="BetaBase", route_prefix="/api/beta", view_prefix="/beta")

    def register_settings(self, app: FastAPI) -> None:
        app.state.beta_secret = app.state.boot_settings.secret_key


class _AlphaDependentModule(ModuleBase):
    meta = ModuleMeta(
        name="AlphaDep",
        route_prefix="/api/alpha",
        view_prefix="/alpha",
        depends_on=("BetaBase",),
    )

    def register_settings(self, app: FastAPI) -> None:
        app.state.alpha_saw_beta = app.state.beta_secret


class _AllowAllPolicy:
    def filter(self, principal, action, stmt):
        return stmt

    def can(self, principal, action, obj) -> bool:
        return True


class _PolicyOwnerModule(ModuleBase):
    meta = ModuleMeta(name="PolicyOwner", route_prefix="/api/policy", view_prefix="/policy")

    def register_settings(self, app: FastAPI) -> None:
        registry = getattr(app.state, "file_access_policies", None)
        if not isinstance(registry, FileAccessPolicyRegistry):
            registry = FileAccessPolicyRegistry()
            app.state.file_access_policies = registry
        registry.register("custom_owner.media", _AllowAllPolicy())


class TestBuildTestApp:
    async def test_returns_fastapi_instance_from_class(self):
        """Passing a ModuleBase subclass instantiates it and returns a FastAPI app."""
        from simple_module_test import build_test_app

        app = build_test_app(_EchoModule)
        assert isinstance(app, FastAPI)

    async def test_returns_fastapi_instance_from_instance(self):
        """Accepts an already-instantiated module too."""
        from simple_module_test import build_test_app

        app = build_test_app(_EchoModule())
        assert isinstance(app, FastAPI)

    async def test_registers_module_routes_with_prefix(self):
        """The module's register_routes() runs and its api routes appear under the prefix."""
        from simple_module_test import build_test_app, effective_route_paths

        app = build_test_app(_EchoModule)
        assert "/api/echo/ping" in effective_route_paths(app)

    async def test_module_accessible_on_app_state(self):
        """The instance is stored on app.state.module and app.state.modules."""
        from simple_module_test import build_test_app

        app = build_test_app(_EchoModule)
        assert isinstance(app.state.module, _EchoModule)
        assert app.state.modules == [app.state.module]

    async def test_mounts_multiple_modules_and_registers_settings(self):
        """Multiple modules mount routes and populate app.state.<pkg> by default."""
        from simple_module_test import build_test_app, effective_route_paths

        ping = _PingModule()
        app = build_test_app(_SettingsEchoModule, ping)
        paths = effective_route_paths(app)
        assert "/api/echo/ping" in paths
        assert "/api/ping/check" in paths
        assert isinstance(app.state.module, _SettingsEchoModule)
        assert app.state.modules == [app.state.module, ping]
        assert isinstance(app.state.echo, _EchoServices)
        assert app.state.echo.settings.greeting == "hello"

    async def test_register_settings_false_skips_settings_hook(self):
        """Passing register_settings=False omits module settings registration."""
        from simple_module_test import build_test_app

        app = build_test_app(_SettingsEchoModule, _PolicyOwnerModule, register_settings=False)
        assert not hasattr(app.state, "echo")
        assert getattr(app.state, _POLICY_MODULES_ATTR, frozenset()) == frozenset()

    async def test_registers_settings_in_dependency_order_with_boot_settings(self, monkeypatch):
        """Dependent modules register after dependencies with fully isolated boot_settings."""
        from simple_module_test import build_test_app
        from simple_module_test.db.database import database_url_for_tests

        monkeypatch.setenv("SM_DATABASE_URL", "postgresql+asyncpg://user:pass@localhost/dev_db")
        monkeypatch.setenv("SM_REDIS_URL", "redis://override:6379/9")
        monkeypatch.setenv("SM_MODULES_ENABLED", "not-valid-json")
        app = build_test_app(_AlphaDependentModule, _BetaBaseModule)
        assert isinstance(app.state.module, _AlphaDependentModule)
        assert app.state.boot_settings.secret_key == "test-secret-key"
        assert app.state.boot_settings.database_url == database_url_for_tests()
        assert app.state.boot_settings.redis_url is None
        assert app.state.boot_settings.modules_enabled is None
        assert app.state.alpha_saw_beta == "test-secret-key"

        unregistered = build_test_app(_AlphaDependentModule, register_settings=False)
        assert unregistered.state.boot_settings.modules_enabled is None

    async def test_records_file_access_policy_ownership_via_run_register_settings(self):
        """Policies registered under non-package owners are attributed to the module."""
        from simple_module_test import build_test_app

        app = build_test_app(_PolicyOwnerModule)
        assert "PolicyOwner" in getattr(app.state, _POLICY_MODULES_ATTR)
        assert check_settings_registration(app, [app.state.module]) == []

    async def test_isolates_from_other_installed_modules(self):
        """build_test_app only mounts the given module — Products/Auth routes are absent."""
        from simple_module_test import build_test_app, effective_route_paths

        app = build_test_app(_EchoModule)
        paths = effective_route_paths(app)
        assert not any(p.startswith("/api/products") for p in paths)
        assert not any(p.startswith("/auth") for p in paths)


# ── pytest plugin fixtures ──────────────────────────────────────────


class TestPluginFixtures:
    async def test_fake_event_bus_fixture_is_fresh_each_test_part1(self, fake_event_bus):
        """First of a pair: publish an event and verify recording."""
        await fake_event_bus.publish(_PingSent(target="first"))
        assert len(fake_event_bus.events) == 1

    async def test_fake_event_bus_fixture_is_fresh_each_test_part2(self, fake_event_bus):
        """Second of the pair: if the fixture leaked state, we'd see the previous event."""
        assert fake_event_bus.events == []

    async def test_build_test_app_fixture_returns_callable(self, build_test_app):
        """The fixture exposes the helper as a callable, composable with other fixtures."""
        app = build_test_app(_EchoModule)
        assert isinstance(app, FastAPI)


def test_build_test_app_names_the_missing_depends_on_module() -> None:
    class _NeedsSettingsModule(ModuleBase):
        meta = ModuleMeta(name="Needs", depends_on=["Settings"], requires_framework=">=1.0,<2.0")

        def register_settings(self, app: FastAPI) -> None:
            app.state.settings.registry.add(object())  # the Settings module never ran

    from simple_module_test import build_test_app

    with pytest.raises(RuntimeError, match="module Needs depends on Settings which was not passed"):
        build_test_app(_NeedsSettingsModule)
