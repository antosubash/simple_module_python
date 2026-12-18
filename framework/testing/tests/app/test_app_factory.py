"""Tests for build_test_app + the bundled pytest fixtures."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, FastAPI
from pydantic_settings import BaseSettings
from simple_module_core import Event, ModuleBase, ModuleMeta
from simple_module_core.settings.module_settings import register_module_settings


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

        app = build_test_app(_SettingsEchoModule, register_settings=False)
        assert not hasattr(app.state, "echo")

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
