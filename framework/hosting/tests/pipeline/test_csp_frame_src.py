"""Host-level ``csp_frame_src`` setting for external iframe embeds (#1331)."""

from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.config.host_settings import HostSettings
from simple_module_hosting.config.settings import Settings


def _parse_csp(header: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for clause in header.split(";"):
        clause = clause.strip()
        if not clause:
            continue
        name, _, rest = clause.partition(" ")
        out[name] = rest.split()
    return out


def test_csp_frame_src_defaults_empty() -> None:
    assert HostSettings().csp_frame_src == []


def test_csp_frame_src_accepts_list_trims_and_deduplicates() -> None:
    cfg = HostSettings(
        csp_frame_src=[
            "  https://www.youtube.com  ",
            "https://www.youtube-nocookie.com",
            "https://www.youtube.com",
            "https://*.vimeo.com",
            "https://embeds.example.com:8443",
            "https://maxport.example.com:65535",
            "https://" + "a" * 63 + ".example.com",
            "https://" + ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61]),  # 253 chars
            "http://localhost:3000",
        ]
    )
    assert cfg.csp_frame_src == [
        "https://www.youtube.com",
        "https://www.youtube-nocookie.com",
        "https://*.vimeo.com",
        "https://embeds.example.com:8443",
        "https://maxport.example.com:65535",
        "https://" + "a" * 63 + ".example.com",
        "https://" + ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61]),
        "http://localhost:3000",
    ]


def test_csp_frame_src_accepts_comma_separated_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "SM_CSP_FRAME_SRC",
        "https://www.youtube.com, https://www.youtube-nocookie.com , ",
    )
    assert HostSettings().csp_frame_src == [
        "https://www.youtube.com",
        "https://www.youtube-nocookie.com",
    ]


def test_csp_frame_src_accepts_json_array_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "SM_CSP_FRAME_SRC",
        '["https://www.youtube.com", "https://player.vimeo.com"]',
    )
    assert HostSettings().csp_frame_src == [
        "https://www.youtube.com",
        "https://player.vimeo.com",
    ]


def test_csp_frame_src_blank_env_var_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SM_CSP_FRAME_SRC", "   ")
    assert HostSettings().csp_frame_src == []


@pytest.mark.parametrize(
    "bad_value",
    [
        ["https://evil.example; script-src *"],
        ["https://evil.example\r\nX-Injected: 1"],
        ["https://evil.example\nscript-src *"],
        ["https://a.example https://b.example"],
        ["'unsafe-inline'"],
        ["*"],
        ["https:"],
        ["https://"],
        ["https://*."],
        ["https://*"],
        ["https://a.*.example.com"],
        ["https://example.com/embed"],
        ["https://user@example.com"],
        ["https://example.com:99999"],
        ["https://example.com:65536"],
        ["https://example.com:0"],
        ["https://example.com:"],
        ["https://example.com?"],
        ["https://example.com#"],
        ["https://foo_bar.example"],
        ["https://evil\\example.com"],
        ["https://[::1]:8443"],
        ["https://" + "a" * 64 + ".example.com"],
        ["https://" + ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 62])],  # 254 chars
        ["javascript://example.com"],
        [""],
        "[not-valid-json",
    ],
)
def test_csp_frame_src_rejects_invalid_or_injected_values(bad_value: object) -> None:
    with pytest.raises(ValidationError):
        HostSettings(csp_frame_src=bad_value)  # type: ignore[arg-type]


async def test_production_csp_emits_frame_src_without_weakening_script_or_default_src(
    settings: Settings,
) -> None:
    prod_settings = settings.model_copy(
        update={
            "environment": "production",
            "secret_key": "a" * 48,
            "csp_frame_src": [
                "https://www.youtube.com",
                "https://www.youtube-nocookie.com",
            ],
        }
    )
    app = create_app(prod_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.example",
    ) as client:
        resp = await client.get("/health/live")

    assert resp.status_code == 200
    directives = _parse_csp(resp.headers["Content-Security-Policy"])
    assert directives["default-src"] == ["'self'"]
    assert "https://www.youtube.com" not in directives["script-src"]
    assert "https://www.youtube.com" not in directives["script-src-elem"]
    assert directives["child-src"] == ["'self'", "blob:"]
    assert directives["frame-src"] == [
        "'self'",
        "blob:",
        "https://www.youtube-nocookie.com",
        "https://www.youtube.com",
    ]


async def test_csp_frame_src_unset_omits_frame_src_and_updates_live(settings: Settings) -> None:
    prod_settings = settings.model_copy(
        update={
            "environment": "production",
            "secret_key": "a" * 48,
            "csp_frame_src": [],
        }
    )
    app = create_app(prod_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.example",
    ) as client:
        before = _parse_csp((await client.get("/health/live")).headers["Content-Security-Policy"])
        assert "frame-src" not in before

        app.state.host.settings = app.state.host.settings.model_copy(
            update={"csp_frame_src": ["https://player.vimeo.com"]}
        )
        after = _parse_csp((await client.get("/health/live")).headers["Content-Security-Policy"])
        assert after["frame-src"] == ["'self'", "blob:", "https://player.vimeo.com"]

        app.state.host.settings = app.state.host.settings.model_copy(update={"csp_frame_src": []})
        cleared = _parse_csp((await client.get("/health/live")).headers["Content-Security-Policy"])
        assert "frame-src" not in cleared


async def test_mounted_subapp_inherits_host_csp_frame_src_and_live_updates(
    settings: Settings,
) -> None:
    from fastapi import FastAPI

    prod_settings = settings.model_copy(
        update={
            "environment": "production",
            "secret_key": "a" * 48,
            "auth_public_paths": ["/sub"],
            "csp_frame_src": ["https://www.youtube.com"],
        }
    )
    app = create_app(prod_settings)
    child = FastAPI()

    @child.get("/ping")
    async def _ping() -> dict[str, bool]:
        return {"ok": True}

    app.mount("/sub", child)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.example",
    ) as client:
        resp = await client.get("/sub/ping")
        assert resp.status_code == 200
        csp = _parse_csp(resp.headers["Content-Security-Policy"])
        assert csp["frame-src"] == ["'self'", "blob:", "https://www.youtube.com"]

        app.state.host.settings = app.state.host.settings.model_copy(
            update={"csp_frame_src": ["https://player.vimeo.com"]}
        )
        updated = _parse_csp((await client.get("/sub/ping")).headers["Content-Security-Policy"])
        assert updated["frame-src"] == ["'self'", "blob:", "https://player.vimeo.com"]
