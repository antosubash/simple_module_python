"""CSP providers follow runtime state instead of freezing at boot (#434).

``register_csp_sources`` runs before DB settings hydrate, so an origin that
comes from a setting (a configurable tile server, an analytics host) cannot be
a static ``add()``. A provider is evaluated per response against ``app``.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import httpx
import pytest
import simple_module_hosting.boot.app_builder as app_builder
from _csp_helpers import CSP_HEADER as _CSP
from _csp_helpers import fetch_csp as _csp
from _csp_helpers import make_csp_app as _app
from simple_module_core import ModuleBase, ModuleMeta, add_csp_source
from simple_module_core.web.csp import CspSourceRegistry
from simple_module_hosting.pipeline._csp_dynamic import _CACHE_MAX
from simple_module_hosting.pipeline.middleware import SecurityHeadersMiddleware
from simple_module_test.app.fixtures import _build_app
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route


class TilesModule(ModuleBase):
    """Reads its tile origin from (DB-hydrated) settings on ``app.state``."""

    meta = ModuleMeta(name="CspTiles")

    def register_settings(self, app) -> None:
        app.state.csptiles = SimpleNamespace(tile_origin="https://tiles-a.example")

    def register_csp_sources(self, registry: CspSourceRegistry) -> None:
        registry.add_provider(lambda app: [("img-src", app.state.csptiles.tile_origin)])


@pytest.fixture
async def tiles_app(monkeypatch, settings):
    real_discover = app_builder.discover_modules
    monkeypatch.setattr(
        app_builder, "discover_modules", lambda *a, **k: [*real_discover(*a, **k), TilesModule()]
    )
    async for application in _build_app(settings, seed_admin=True):
        yield application


class TestThroughCreateApp:
    async def test_provider_origin_reaches_real_response(self, tiles_app) -> None:
        assert "https://tiles-a.example" in await _csp(tiles_app)

    async def test_changed_setting_changes_next_response(self, tiles_app) -> None:
        await _csp(tiles_app)
        tiles_app.state.csptiles.tile_origin = "https://tiles-b.example"
        csp = await _csp(tiles_app)
        assert "https://tiles-b.example" in csp
        assert "https://tiles-a.example" not in csp


class TestMiddleware:
    async def test_no_providers_header_identical_to_static(self) -> None:
        reg = CspSourceRegistry()
        reg.add("style-src", "https://rsms.me")
        assert await _csp(_app(None), "/") == SecurityHeadersMiddleware.DEFAULT_CSP
        assert await _csp(_app(reg), "/") == SecurityHeadersMiddleware.DEFAULT_CSP

    async def test_raising_provider_leaves_static_policy(self, caplog) -> None:
        reg = CspSourceRegistry()

        def boom(app):
            raise RuntimeError("settings not hydrated")

        reg.add_provider(boom)
        app = _app(reg)
        with caplog.at_level(logging.WARNING):
            assert await _csp(app, "/") == SecurityHeadersMiddleware.DEFAULT_CSP
            assert await _csp(app, "/") == SecurityHeadersMiddleware.DEFAULT_CSP
        # Logged once per distinct failure, not once per response.
        assert sum("settings not hydrated" in r.getMessage() for r in caplog.records) == 1

    async def test_invalid_pair_dropped_valid_pair_kept(self, caplog) -> None:
        reg = CspSourceRegistry()
        reg.add_provider(
            lambda app: [
                ("default-src", "*"),
                ("img-src", "https://x; script-src *"),
                ("img-src", "https://ok.example"),
            ]
        )
        with caplog.at_level(logging.WARNING):
            csp = await _csp(_app(reg), "/")
        assert "https://ok.example" in csp
        assert "script-src *" not in csp
        assert "default-src 'self';" in csp
        assert any("default-src" in r.getMessage() for r in caplog.records)

    async def test_only_invalid_pairs_leave_static_policy(self) -> None:
        reg = CspSourceRegistry()
        reg.add_provider(lambda app: [("img-src", "")])
        assert await _csp(_app(reg), "/") == SecurityHeadersMiddleware.DEFAULT_CSP

    async def test_static_sources_kept_alongside_provider_sources(self) -> None:
        reg = CspSourceRegistry()
        reg.add("style-src", "https://rsms.me")
        reg.add_provider(lambda app: [("connect-src", app.state.api)])
        base = reg.extend_policy(SecurityHeadersMiddleware.DEFAULT_CSP)
        csp = await _csp(_app(reg, {"api": "https://api.example"}, base), "/")
        assert "https://rsms.me" in csp
        assert "connect-src 'self' https://api.example" in csp

    @pytest.mark.parametrize(
        "source",
        [
            "https://exämple.com",
            "https://x.example\x00",
            "https://x.example\x7f",
            "https://x\u2028y",
        ],
    )
    async def test_unencodable_source_never_breaks_the_response(self, source) -> None:
        # An admin-edited setting is the usual input: a value the header
        # encoder cannot carry must be dropped, not 500 every page — including
        # the settings page needed to correct it.
        reg = CspSourceRegistry()
        reg.add_provider(lambda app: [("img-src", source)])
        assert await _csp(_app(reg), "/") == SecurityHeadersMiddleware.DEFAULT_CSP

    async def test_policy_build_failure_falls_back_to_static(self, monkeypatch) -> None:
        reg = CspSourceRegistry()
        reg.add_provider(lambda app: [("img-src", "https://ok.example")])

        def broken(*_a, **_k):
            raise RuntimeError("boom")

        monkeypatch.setattr(reg, "extend_policy", broken)
        assert await _csp(_app(reg), "/") == SecurityHeadersMiddleware.DEFAULT_CSP

    async def test_duplicate_directive_in_base_policy_keeps_first_occurrence(self) -> None:
        async def page(request):
            add_csp_source(request, "connect-src", "https://api.example")
            return PlainTextResponse("ok")

        async def mixed_case(request):
            add_csp_source(request, "img-src", "https://tiles.example")
            return PlainTextResponse("ok")

        inner = Starlette(routes=[Route("/page", page)])
        inner.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy="default-src 'self'; img-src 'self'; img-src https:",
        )
        assert (
            await _csp(inner, "/page")
            == "default-src 'self'; img-src 'self'; connect-src 'self' https://api.example"
        )

        # Case-insensitive directives and tab whitespace merge into one clause.
        inner_case = Starlette(routes=[Route("/mixed", mixed_case)])
        inner_case.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy="default-src 'self'; IMG-SRC\t'self'",
        )
        assert (
            await _csp(inner_case, "/mixed")
            == "default-src 'self'; img-src 'self' https://tiles.example"
        )

        # Comma-separated multi-policy CSP preserves each policy's restrictions.
        inner_multi = Starlette(routes=[Route("/page", page)])
        inner_multi.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=(
                "default-src 'self'; img-src https:, default-src https:; img-src 'none'"
            ),
        )
        assert await _csp(inner_multi, "/page") == (
            "default-src 'self'; img-src https:; connect-src 'self' https://api.example, "
            "default-src https:; img-src 'none'; connect-src https: https://api.example"
        )

        # Non-ASCII clauses are ignored per CSP3 (never promoted to active directives).
        inner_non_ascii = Starlette(routes=[Route("/page", page)])
        inner_non_ascii.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy="default-src 'self'; img-src\u00a0https:",
        )
        assert (
            await _csp(inner_non_ascii, "/page")
            == "default-src 'self'; connect-src 'self' https://api.example"
        )

        # Trailing commas, empty-parsed members, and non-restricting members don't narrow img-src.
        inner_frame = Starlette(routes=[Route("/mixed", mixed_case)])
        inner_frame.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=(
                "default-src 'self'; img-src https:, frame-ancestors 'none', ;, "
            ),
        )
        assert await _csp(inner_frame, "/mixed") == (
            "default-src 'self'; img-src https: https://tiles.example, frame-ancestors 'none'"
        )

    async def test_request_source_cache_eviction_stays_bounded(self) -> None:
        async def item(request):
            idx = request.path_params["idx"]
            add_csp_source(request, "img-src", f"https://item-{idx}.tiles.example")
            return PlainTextResponse("ok")

        inner = Starlette(routes=[Route("/items/{idx}", item)])
        mw = SecurityHeadersMiddleware(
            inner, content_security_policy=SecurityHeadersMiddleware.DEFAULT_CSP
        )
        transport = httpx.ASGITransport(app=mw)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for idx in range(_CACHE_MAX + 5):
                resp = await client.get(f"/items/{idx}")
                assert f"https://item-{idx}.tiles.example" in resp.headers[_CSP]
            assert mw._dynamic is not None
            assert len(mw._dynamic._cache) <= _CACHE_MAX
            revisit = await client.get("/items/0")
            assert "https://item-0.tiles.example" in revisit.headers[_CSP]
            assert "https://item-1.tiles.example" not in revisit.headers[_CSP]
