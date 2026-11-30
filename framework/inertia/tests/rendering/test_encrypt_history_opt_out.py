"""Unit tests for InertiaConfig.encrypt_history and per-render overrides (#1334)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates
from simple_module_inertia import Inertia, InertiaConfig


def _inertia_request() -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/batches",
        "query_string": b"",
        "headers": [(b"x-inertia", b"true"), (b"x-inertia-version", b"1.0")],
        "scheme": "https",
        "server": ("app.example", 443),
    }
    return Request(scope)


def _config(tmp_path: Path, *, encrypt_history: bool = False) -> InertiaConfig:
    return InertiaConfig(
        templates=Jinja2Templates(directory=tmp_path),
        version="1.0",
        encrypt_history=encrypt_history,
    )


async def test_config_default_and_opt_in(tmp_path: Path) -> None:
    off = Inertia(_inertia_request(), _config(tmp_path))
    resp_off = await off.render("Batches/Index", {})
    assert "encryptHistory" not in json.loads(resp_off.body)

    on = Inertia(_inertia_request(), _config(tmp_path, encrypt_history=True))
    resp_on = await on.render("Batches/Index", {})
    assert json.loads(resp_on.body)["encryptHistory"] is True


async def test_render_flag_overrides_config_and_fluent_calls(tmp_path: Path) -> None:
    inertia = Inertia(_inertia_request(), _config(tmp_path, encrypt_history=True))
    resp = await inertia.render("Batches/Index", {}, encrypt_history=False)
    assert "encryptHistory" not in json.loads(resp.body)

    inertia_off = Inertia(_inertia_request(), _config(tmp_path, encrypt_history=False))
    resp_on = await inertia_off.render("Batches/Index", {}, encrypt_history=True)
    assert json.loads(resp_on.body)["encryptHistory"] is True

    inertia_fluent_off = Inertia(_inertia_request(), _config(tmp_path, encrypt_history=True))
    inertia_fluent_off.encrypt_history(False)
    resp_fluent = await inertia_fluent_off.render("Batches/Index", {})
    assert "encryptHistory" not in json.loads(resp_fluent.body)
