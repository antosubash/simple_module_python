"""The gate shows the app's identity, and lets only its own images through."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from _site_lock_i18n import host_services
from fastapi import FastAPI
from site_lock.core import constants as c
from site_lock.core.settings import SiteLockSettings
from site_lock.core.state import SiteLockState
from site_lock.web.middleware import SiteLockMiddleware, _is_brand_image
from starlette.middleware.sessions import SessionMiddleware

LOGO = "/api/branding/logo"


def _client(**images: str) -> httpx.AsyncClient:
    app = FastAPI()
    app.state.site_lock = SiteLockState(settings=SiteLockSettings(enabled=True, password="pw"))
    app.state.sm = host_services()
    app.state.branding = SimpleNamespace(
        settings=SimpleNamespace(app_name="Acme", primary_color=""), **images
    )

    async def _handler(path: str = "") -> dict[str, bool]:
        return {"ok": True}

    app.add_api_route("/{path:path}", _handler, methods=["GET", "POST", "DELETE"])
    app.add_middleware(SiteLockMiddleware)
    app.add_middleware(SessionMiddleware, secret_key="test-site-lock-secret")
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", follow_redirects=False
    )


async def test_every_gate_response_names_the_app() -> None:
    async with _client(logo_url=f"{LOGO}?v=1") as client:
        page = await client.get(c.UNLOCK_PATH)
        wrong = await client.post(c.UNLOCK_PATH, data={"password": "x"})
    for response in (page, wrong):
        assert "<span>Acme</span>" in response.text
        assert f'src="{LOGO}?v=1"' in response.text


async def test_the_images_the_page_shows_load_while_locked() -> None:
    async with _client(logo_url=f"{LOGO}?v=1") as client:
        assert (await client.get(f"{LOGO}?v=1")).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", LOGO), ("DELETE", LOGO), ("GET", f"{LOGO}/x"), ("GET", "/api/branding/logo-dark")],
)
async def test_nothing_else_gets_past_the_gate(method: str, path: str) -> None:
    async with _client(logo_url=f"{LOGO}?v=1") as client:
        assert (await client.request(method, path)).status_code == 403


async def test_a_logo_that_is_not_set_stays_gated() -> None:
    async with _client() as client:
        assert (await client.get(LOGO)).status_code == 403


async def test_an_unset_image_does_not_match_an_empty_path() -> None:
    """Some servers pass ``GET ?x`` on with an empty path."""
    app = FastAPI()
    app.state.branding = SimpleNamespace(
        settings=SimpleNamespace(app_name="Acme", primary_color=""), logo_url=f"{LOGO}?v=1"
    )
    for path in ("", "image/svg+xml,"):
        assert not _is_brand_image({"type": "http", "method": "GET", "path": path, "app": app})
