"""Request-aware CSP providers and per-response CSP helpers (#1357)."""

from __future__ import annotations

import functools
import logging
import re
from types import SimpleNamespace

import httpx
import simple_module_hosting.boot.app_builder as app_builder
from fastapi import Request
from simple_module_core import ModuleBase, ModuleMeta, add_csp_source, add_csp_sources
from simple_module_core.web.csp import REQUEST_CSP_SOURCES_STATE_KEY, CspSourceRegistry
from simple_module_hosting.pipeline.middleware import SecurityHeadersMiddleware
from simple_module_test.app.fixtures import _build_app
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.routing import Route

_CSP = "content-security-policy"


async def _csp(app, path: str = "/") -> str:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        resp = await c.get(path)
    return re.sub(r"'nonce-[^']+' ", "", resp.headers[_CSP])


def _app(
    registry: CspSourceRegistry | None,
    csp: str = SecurityHeadersMiddleware.DEFAULT_CSP,
) -> Starlette:
    async def ok(_request):
        return PlainTextResponse("ok")

    inner = Starlette(routes=[Route("/", ok)])
    inner.add_middleware(
        SecurityHeadersMiddleware,
        content_security_policy=csp,
        csp_registry=registry,
    )
    return inner


class TestRequestAwareProviders:
    """Request-aware providers and per-response CSP helpers (#1357)."""

    async def test_two_arg_provider_sees_path_params_headers_and_state(self) -> None:
        reg = CspSourceRegistry()

        def provider(_app, request):
            campaign = request.path_params.get("campaign")
            out: list[tuple[str, str]] = []
            if campaign:
                out.append(("img-src", f"https://{campaign}.tiles.example"))
            if origin := request.headers.get("x-tile-origin"):
                out.append(("connect-src", origin))
            if extra := getattr(request.state, "extra_img", None):
                out.append(("img-src", extra))
            return out

        reg.add_provider(provider)

        async def show_campaign(request):
            request.state.extra_img = "https://state.tiles.example"
            return PlainTextResponse(request.path_params["campaign"])

        async def plain(_request):
            return PlainTextResponse("plain")

        inner = Starlette(
            routes=[
                Route("/campaigns/{campaign}", show_campaign),
                Route("/plain", plain),
            ]
        )
        inner.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=SecurityHeadersMiddleware.DEFAULT_CSP,
            csp_registry=reg,
        )

        transport = httpx.ASGITransport(app=inner)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            r1 = await c.get(
                "/campaigns/alpha",
                headers={"x-tile-origin": "https://api-alpha.example"},
            )
            r2 = await c.get("/campaigns/beta")
            r3 = await c.get("/plain")

        csp1 = r1.headers[_CSP]
        csp2 = r2.headers[_CSP]
        csp3 = r3.headers[_CSP]

        assert "https://alpha.tiles.example" in csp1
        assert "https://state.tiles.example" in csp1
        assert "https://api-alpha.example" in csp1
        assert "'nonce-" in csp1

        assert "https://beta.tiles.example" in csp2
        assert "https://alpha.tiles.example" not in csp2
        assert "https://api-alpha.example" not in csp2

        assert "tiles.example" not in csp3
        assert "api-alpha.example" not in csp3

    async def test_default_arg_capture_stays_single_arg_provider(self) -> None:
        reg = CspSourceRegistry()
        captured = SimpleNamespace(origin="https://captured.example")
        reg.add_provider(lambda _app, _cap=captured: [("img-src", _cap.origin)])
        csp = await _csp(_app(reg), "/")
        assert "https://captured.example" in csp

    async def test_kwonly_optional_partial_and_callable_class_providers(self) -> None:
        reg = CspSourceRegistry()

        def kw_only(_app, *, request):
            return [("img-src", f"https://kw-{request.url.path.strip('/')}.example")]

        def opt_req(_app, request=None):
            assert request is not None
            return [("connect-src", "https://opt.example")]

        def base_fn(prefix: str, _app, request):
            return [("font-src", f"https://{prefix}-{request.method.lower()}.example")]

        class CallableProvider:
            def __call__(self, _app, request):
                return [("media-src", f"https://cls-{request.url.path.strip('/')}.example")]

        reg.add_provider(kw_only)
        reg.add_provider(opt_req)
        reg.add_provider(functools.partial(base_fn, "part"))
        reg.add_provider(CallableProvider())

        async def page(_request):
            return PlainTextResponse("ok")

        inner = Starlette(routes=[Route("/map", page)])
        inner.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=SecurityHeadersMiddleware.DEFAULT_CSP,
            csp_registry=reg,
        )
        csp = await _csp(inner, "/map")
        assert "https://kw-map.example" in csp
        assert "https://opt.example" in csp
        assert "https://part-get.example" in csp
        assert "https://cls-map.example" in csp

    async def test_route_add_csp_source_scoped_to_single_response_without_registry(self) -> None:
        async def campaign(request):
            cid = request.path_params["cid"]
            add_csp_source(request, "img-src", f"https://{cid}.tiles.example")
            add_csp_sources(
                request,
                [
                    ("connect-src", f"https://{cid}.api.example"),
                    ("img-src", f"https://{cid}.tiles.example"),
                ],
            )
            return PlainTextResponse(cid)

        async def other(_request):
            return PlainTextResponse("other")

        inner = Starlette(
            routes=[
                Route("/campaigns/{cid}", campaign),
                Route("/other", other),
            ]
        )
        # No csp_registry passed at all — per-request sources still apply.
        inner.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=SecurityHeadersMiddleware.DEFAULT_CSP,
        )

        csp_one = await _csp(inner, "/campaigns/one")
        csp_two = await _csp(inner, "/campaigns/two")
        csp_other = await _csp(inner, "/other")

        assert "https://one.tiles.example" in csp_one
        assert "https://one.api.example" in csp_one
        assert csp_one.count("https://one.tiles.example") == 1

        assert "https://two.tiles.example" in csp_two
        assert "https://one.tiles.example" not in csp_two

        assert csp_other == SecurityHeadersMiddleware.DEFAULT_CSP

    async def test_route_add_csp_source_works_with_streaming_response(self) -> None:
        async def stream(request):
            add_csp_source(request, "connect-src", "https://stream.example")

            async def body():
                yield b"chunk-1"
                yield b"chunk-2"

            return StreamingResponse(body(), media_type="text/plain")

        inner = Starlette(routes=[Route("/stream", stream)])
        inner.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=SecurityHeadersMiddleware.DEFAULT_CSP,
        )
        transport = httpx.ASGITransport(app=inner)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            resp = await c.get("/stream")
        assert resp.text == "chunk-1chunk-2"
        assert "https://stream.example" in resp.headers[_CSP]
        assert "'nonce-" in resp.headers[_CSP]

    async def test_tampered_request_state_sources_fail_closed(self, caplog) -> None:
        async def tampered(request):
            setattr(
                request.state,
                REQUEST_CSP_SOURCES_STATE_KEY,
                [
                    ("default-src", "*"),
                    ("img-src", "https://bad.example\r\nX-Evil: 1"),
                    ("img-src", "https://bad.example; script-src *"),
                    ("img-src", "https://safe.example"),
                ],
            )
            return PlainTextResponse("ok")

        async def non_iterable(request):
            setattr(request.state, REQUEST_CSP_SOURCES_STATE_KEY, 12345)
            return PlainTextResponse("ok")

        inner = Starlette(
            routes=[
                Route("/tampered", tampered),
                Route("/non-iterable", non_iterable),
            ]
        )
        inner.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=SecurityHeadersMiddleware.DEFAULT_CSP,
        )
        with caplog.at_level(logging.WARNING):
            csp_tampered = await _csp(inner, "/tampered")
            csp_bad = await _csp(inner, "/non-iterable")

        assert "https://safe.example" in csp_tampered
        assert "X-Evil" not in csp_tampered
        assert "script-src *" not in csp_tampered
        assert "default-src 'self';" in csp_tampered
        assert csp_bad == SecurityHeadersMiddleware.DEFAULT_CSP

    async def test_end_to_end_module_per_resource_csp_through_create_app(
        self, monkeypatch, settings
    ) -> None:
        class CampaignMapModule(ModuleBase):
            meta = ModuleMeta(name="CampaignMap", view_prefix="")

            def register_public_routes(self, registry) -> None:
                registry.add_prefix("/campaigns")

            def register_csp_sources(self, registry: CspSourceRegistry) -> None:
                registry.add_provider(
                    lambda _app, req: (
                        [("img-src", "https://provider-campaign.example")]
                        if req.url.path.startswith("/campaigns/")
                        else []
                    )
                )

            def register_routes(self, api_router, view_router) -> None:
                @view_router.get("/campaigns/{cid}")
                async def show(cid: str, request: Request) -> dict[str, str]:
                    add_csp_source(request, "connect-src", f"https://{cid}.tiles.example")
                    return {"cid": cid}

        real_discover = app_builder.discover_modules
        monkeypatch.setattr(
            app_builder,
            "discover_modules",
            lambda *a, **k: [*real_discover(*a, **k), CampaignMapModule()],
        )
        async for application in _build_app(settings, seed_admin=True):
            csp_campaign = await _csp(application, "/campaigns/forest")
            csp_health = await _csp(application, "/health/live")

        assert "https://provider-campaign.example" in csp_campaign
        assert "https://forest.tiles.example" in csp_campaign
        assert "https://provider-campaign.example" not in csp_health
        assert "https://forest.tiles.example" not in csp_health
