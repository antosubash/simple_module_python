"""Tests for HostSettings.expose_required_permission (#1253)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from simple_module_core.access.permission_denied import PermissionDenied
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_hosting.config.settings import Settings
from simple_module_test import inertia_page


@pytest.mark.parametrize(
    ("mode", "path", "expected_perm", "expected_json_detail"),
    [
        (
            "always",
            "/campaigns/secret",
            "campaigns.admin_any",
            "Permission required: campaigns.admin_any",
        ),
        ("admin_only", "/campaigns/secret", None, "Forbidden"),
        (
            "admin_only",
            "/admin/campaigns",
            "campaigns.admin_any",
            "Permission required: campaigns.admin_any",
        ),
        ("never", "/admin/campaigns", None, "Forbidden"),
        ("never", "/campaigns/secret", None, "Forbidden"),
    ],
)
async def test_expose_required_permission_modes(mode, path, expected_perm, expected_json_detail):
    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        environment="testing",
        secret_key="x" * 32,
        modules_enabled=["Auth"],
    )
    app = create_app(settings)
    app.state.host = SimpleNamespace(settings=HostSettings(expose_required_permission=mode))

    @app.get(path)
    async def guarded():
        raise PermissionDenied("campaigns.admin_any")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        page_resp = await client.get(
            path, headers={"X-Inertia": "true", "X-Inertia-Version": "1.0"}
        )
        assert page_resp.status_code == 403
        props = inertia_page(page_resp).props
        assert props["required_permission"] == expected_perm
        if expected_perm is None:
            assert "campaigns.admin_any" not in page_resp.text

        api_resp = await client.get(path, headers={"Accept": "application/json"})
        assert api_resp.status_code == 403
        assert api_resp.json() == {"detail": expected_json_detail}


async def test_custom_permission_denied_detail_is_redacted_when_suppressed():
    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        environment="testing",
        secret_key="x" * 32,
        modules_enabled=["Auth"],
    )
    app = create_app(settings)
    app.state.host = SimpleNamespace(settings=HostSettings(expose_required_permission="admin_only"))

    @app.get("/campaigns/custom")
    async def custom_denied():
        raise PermissionDenied("campaigns.secret", "Missing campaigns.secret grant")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        page_resp = await client.get(
            "/campaigns/custom", headers={"X-Inertia": "true", "X-Inertia-Version": "1.0"}
        )
        assert page_resp.status_code == 403
        props = inertia_page(page_resp).props
        assert props["required_permission"] is None
        assert props["message"] == ""
        assert "campaigns.secret" not in page_resp.text

        api_resp = await client.get("/campaigns/custom", headers={"Accept": "application/json"})
        assert api_resp.status_code == 403
        assert api_resp.json() == {"detail": "Forbidden"}
