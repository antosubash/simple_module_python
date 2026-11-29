"""Tests for RFC 8628 browser device login in ``simple_module_remote``."""

from __future__ import annotations

import json

import httpx
import pytest
from simple_module_remote.commands import device_login

SECRET = "smpat_device_token_1234567890"
WHO = {
    "id": "u-1",
    "email": "ada@example.com",
    "auth_kind": "pat",
    "scopes": ["host.openapi.read"],
    "tenant_id": "t-1",
    "tenant_slug": "acme",
    "roles": ["admin"],
}
MINI_OPENAPI = {
    "openapi": "3.1.0",
    "info": {"title": "Test", "version": "1.0.0"},
    "paths": {},
}


@pytest.fixture
def fast_sleep(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(device_login, "_sleep", lambda s: sleeps.append(s))
    return sleeps


def test_device_login_no_browser_happy_path(
    make_cli, keyring_store, logged_in, fast_sleep, monkeypatch
):
    opened: list[str] = []
    monkeypatch.setattr(device_login, "_open_browser", lambda url: opened.append(url) or True)
    polls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal polls
        if req.url.path == "/api/api_tokens/device/start":
            body = json.loads(req.content)
            assert body["client_name"] == "smdev"
            assert body["hostname"]
            assert body["tenant"] == "acme"
            return httpx.Response(
                200,
                json={
                    "device_code": "dev-code-1",
                    "user_code": "ABCD-2345",
                    "verification_uri": "http://localhost:8000/api-tokens/device",
                    "expires_in": 600,
                    "interval": 5,
                },
            )
        if req.url.path == "/api/api_tokens/device/token":
            polls += 1
            if polls == 1:
                return httpx.Response(400, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"access_token": SECRET, "token_type": "bearer"})
        if req.url.path == "/api/_meta/whoami":
            assert req.headers["Authorization"] == f"Bearer {SECRET}"
            return httpx.Response(200, json=WHO)
        if req.url.path == "/api/_meta/openapi":
            return httpx.Response(200, json=MINI_OPENAPI)
        return httpx.Response(404)

    cli = make_cli(handler)
    runner = logged_in(cli, login=False)
    result = runner.invoke(cli, ["--tenant", "acme", "login", "--no-browser"])
    assert result.exit_code == 0, result.output
    assert "ABCD-2345" in result.output
    assert "http://localhost:8000/api-tokens/device?code=ABCD-2345" in result.output
    assert "logged in to dev/acme as ada@example.com" in result.output
    assert SECRET not in result.output
    assert opened == []
    assert fast_sleep == [5.0, 5.0]
    assert ("smdev", "dev/acme") in keyring_store.creds


def test_device_login_opens_browser_by_default(make_cli, logged_in, fast_sleep, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(device_login, "_open_browser", lambda url: opened.append(url) or True)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/api_tokens/device/start":
            return httpx.Response(
                200,
                json={
                    "device_code": "dev-code-2",
                    "user_code": "WXYZ-6789",
                    "verification_uri": "http://localhost:8000/api-tokens/device",
                    "expires_in": 600,
                    "interval": 5,
                },
            )
        if req.url.path == "/api/api_tokens/device/token":
            return httpx.Response(200, json={"access_token": SECRET, "token_type": "bearer"})
        if req.url.path == "/api/_meta/whoami":
            return httpx.Response(200, json=WHO)
        if req.url.path == "/api/_meta/openapi":
            return httpx.Response(403, json={"detail": "missing host.openapi.read"})
        return httpx.Response(404)

    cli = make_cli(handler)
    runner = logged_in(cli, login=False)
    result = runner.invoke(cli, ["login"])
    assert result.exit_code == 0, result.output
    assert opened == ["http://localhost:8000/api-tokens/device?code=WXYZ-6789"]
    # Best-effort schema sync only warns on 403.
    assert "warning: could not sync schema" in result.output


def test_device_login_slow_down_backs_off(make_cli, logged_in, fast_sleep):
    polls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal polls
        if req.url.path == "/api/api_tokens/device/start":
            return httpx.Response(
                200,
                json={
                    "device_code": "dev-slow",
                    "user_code": "SLOW-2345",
                    "verification_uri": "http://localhost:8000/api-tokens/device",
                    "expires_in": 600,
                    "interval": 5,
                },
            )
        if req.url.path == "/api/api_tokens/device/token":
            polls += 1
            if polls == 1:
                return httpx.Response(400, json={"error": "slow_down", "interval": 10})
            return httpx.Response(200, json={"access_token": SECRET, "token_type": "bearer"})
        if req.url.path == "/api/_meta/whoami":
            return httpx.Response(200, json=WHO)
        return httpx.Response(404)

    cli = make_cli(handler)
    runner = logged_in(cli, login=False)
    result = runner.invoke(cli, ["login", "--no-browser"])
    assert result.exit_code == 0, result.output
    assert fast_sleep == [5.0, 10.0]


@pytest.mark.parametrize(
    ("error_code", "expected_text"),
    [
        ("access_denied", "denied"),
        ("expired_token", "expired"),
    ],
)
def test_device_login_terminal_errors(
    make_cli, keyring_store, logged_in, fast_sleep, error_code, expected_text
):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/api_tokens/device/start":
            return httpx.Response(
                200,
                json={
                    "device_code": "dev-err",
                    "user_code": "ERRR-2345",
                    "verification_uri": "http://localhost:8000/api-tokens/device",
                    "expires_in": 600,
                    "interval": 5,
                },
            )
        if req.url.path == "/api/api_tokens/device/token":
            return httpx.Response(400, json={"error": error_code})
        return httpx.Response(404)

    cli = make_cli(handler)
    runner = logged_in(cli, login=False)
    result = runner.invoke(cli, ["login", "--no-browser"])
    assert result.exit_code == 1
    assert expected_text in result.output
    assert keyring_store.creds == {}


def test_device_login_rejects_cross_origin_verification_uri(make_cli, keyring_store, logged_in):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "device_code": "dev-evil",
                "user_code": "EVIL-2345",
                "verification_uri": "https://evil.example/phish",
                "expires_in": 600,
                "interval": 5,
            },
        )

    cli = make_cli(handler)
    runner = logged_in(cli, login=False)
    result = runner.invoke(cli, ["login", "--no-browser"])
    assert result.exit_code == 1
    assert "origin" in result.output
    assert keyring_store.creds == {}
