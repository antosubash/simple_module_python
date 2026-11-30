"""Host-level and per-response opt-out of Inertia encryptHistory (#1334)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_hosting.config.settings import Settings
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_test import inertia_headers, inertia_page
from starlette.requests import Request


def test_host_setting_defaults_true_and_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert HostSettings().inertia_encrypt_history is True
    monkeypatch.setenv("SM_INERTIA_ENCRYPT_HISTORY", "false")
    assert HostSettings().inertia_encrypt_history is False


def _app_with_test_routes(settings: Settings, *, authenticated: bool = True) -> Any:
    app = create_app(settings.model_copy(update={"auth_public_paths": ["/_test"]}))

    def _set_user(request: Request) -> None:
        request.state.user = SimpleNamespace(id="u1", roles=[]) if authenticated else None

    @app.get("/_test/default", response_model=None)
    async def _default_page(request: Request, inertia: InertiaDep) -> Any:
        _set_user(request)
        return await inertia.render("Test/Default", {})

    @app.get("/_test/opt-out", response_model=None)
    async def _opt_out_page(request: Request, inertia: InertiaDep) -> Any:
        _set_user(request)
        return await inertia.render("Test/OptOut", {}, encrypt_history=False)

    @app.get("/_test/opt-in", response_model=None)
    async def _opt_in_page(request: Request, inertia: InertiaDep) -> Any:
        _set_user(request)
        return await inertia.render("Test/OptIn", {}, encrypt_history=True)

    @app.get("/_test/fluent-opt-out", response_model=None)
    async def _fluent_opt_out_page(request: Request, inertia: InertiaDep) -> Any:
        _set_user(request)
        inertia.encrypt_history(False)
        return await inertia.render("Test/FluentOptOut", {})

    @app.get("/_test/fluent-opt-in", response_model=None)
    async def _fluent_opt_in_page(request: Request, inertia: InertiaDep) -> Any:
        _set_user(request)
        inertia.encrypt_history(True)
        return await inertia.render("Test/FluentOptIn", {})

    return app


async def test_default_enabled_and_per_response_opt_out(settings: Settings) -> None:
    app = _app_with_test_routes(settings.model_copy(update={"inertia_encrypt_history": True}))
    headers = inertia_headers(app)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.example",
    ) as client:
        default_resp = await client.get("/_test/default", headers=headers)
        assert default_resp.status_code == 200
        assert inertia_page(default_resp).encrypt_history is True

        opt_out_resp = await client.get("/_test/opt-out", headers=headers)
        assert opt_out_resp.status_code == 200
        assert inertia_page(opt_out_resp).encrypt_history is False

        fluent_resp = await client.get("/_test/fluent-opt-out", headers=headers)
        assert fluent_resp.status_code == 200
        assert inertia_page(fluent_resp).encrypt_history is False


async def test_host_opt_out_and_per_response_opt_in_and_live_toggle(settings: Settings) -> None:
    app = _app_with_test_routes(settings.model_copy(update={"inertia_encrypt_history": False}))
    headers = inertia_headers(app)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.example",
    ) as client:
        default_resp = await client.get("/_test/default", headers=headers)
        assert default_resp.status_code == 200
        assert inertia_page(default_resp).encrypt_history is False

        opt_in_resp = await client.get("/_test/opt-in", headers=headers)
        assert opt_in_resp.status_code == 200
        assert inertia_page(opt_in_resp).encrypt_history is True

        # Toggling the host setting live takes effect on the next request.
        app.state.host.settings = app.state.host.settings.model_copy(
            update={"inertia_encrypt_history": True}
        )
        after_resp = await client.get("/_test/default", headers=headers)
        assert after_resp.status_code == 200
        assert inertia_page(after_resp).encrypt_history is True


async def test_explicit_opt_in_omitted_on_insecure_non_loopback_http(settings: Settings) -> None:
    app = _app_with_test_routes(settings.model_copy(update={"inertia_encrypt_history": False}))
    headers = inertia_headers(app)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://192.168.1.50:8000",
    ) as insecure_client:
        kw_resp = await insecure_client.get("/_test/opt-in", headers=headers)
        assert kw_resp.status_code == 200
        assert inertia_page(kw_resp).encrypt_history is False

        fluent_resp = await insecure_client.get("/_test/fluent-opt-in", headers=headers)
        assert fluent_resp.status_code == 200
        assert inertia_page(fluent_resp).encrypt_history is False

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.example",
    ) as https_client:
        kw_resp = await https_client.get("/_test/opt-in", headers=headers)
        assert kw_resp.status_code == 200
        assert inertia_page(kw_resp).encrypt_history is True

        fluent_resp = await https_client.get("/_test/fluent-opt-in", headers=headers)
        assert fluent_resp.status_code == 200
        assert inertia_page(fluent_resp).encrypt_history is True


async def test_config_default_encrypt_history_suppressed_on_insecure_http(
    tmp_path: Any,
) -> None:
    import json

    from fastapi.templating import Jinja2Templates
    from simple_module_hosting.frontend.inertia_deps import apply_inertia_history_policy
    from simple_module_inertia import Inertia, InertiaConfig

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/page",
            "query_string": b"",
            "headers": [(b"x-inertia", b"true"), (b"x-inertia-version", b"1")],
            "scheme": "http",
            "server": ("192.168.1.50", 80),
        }
    )
    config = InertiaConfig(
        templates=Jinja2Templates(directory=tmp_path),
        version="1",
        encrypt_history=True,
    )
    inertia = Inertia(request, config)
    apply_inertia_history_policy(request, inertia)
    response = await inertia.render("Test/ConfigDefault", {})
    assert "encryptHistory" not in json.loads(response.body)
