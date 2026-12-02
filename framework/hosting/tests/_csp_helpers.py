"""Shared helpers for hosting CSP provider and request-context tests."""

from __future__ import annotations

import re

import httpx
from simple_module_core.web.csp import CspSourceRegistry
from simple_module_hosting.pipeline.middleware import SecurityHeadersMiddleware
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

CSP_HEADER = "content-security-policy"


async def fetch_csp(app, path: str = "/health/live") -> str:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(path)
    # Compare the policy structure independently of the per-request nonce.
    return re.sub(r"'nonce-[^']+' ", "", resp.headers[CSP_HEADER])


def make_csp_app(
    registry: CspSourceRegistry | None,
    state: dict | None = None,
    csp: str = SecurityHeadersMiddleware.DEFAULT_CSP,
) -> Starlette:
    async def ok(_request):
        return PlainTextResponse("ok")

    inner = Starlette(routes=[Route("/", ok)])
    for key, value in (state or {}).items():
        setattr(inner.state, key, value)
    inner.add_middleware(
        SecurityHeadersMiddleware,
        content_security_policy=csp,
        csp_registry=registry,
    )
    return inner
