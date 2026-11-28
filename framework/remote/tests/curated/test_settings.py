"""Unit tests for the first-party ``settings`` curated commands."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import httpx
import pytest
from simple_module_remote.curated.settings import SETTINGS_REQUIRED_OPS
from simple_module_remote.curated.settings_io import SECRET_MASK


def _settings_schema(tmp_path: Path) -> Path:
    spec = {
        "settings_list_modules": ("/api/settings/modules", "get"),
        "settings_update_module": ("/api/settings/modules/{package}", "put"),
        "settings_clear_module_field": ("/api/settings/modules/{package}/{field}", "delete"),
    }
    assert set(spec) == set(SETTINGS_REQUIRED_OPS)
    paths: dict[str, Any] = {
        "/api/_meta/whoami": {
            "get": {"tags": ["Meta"], "operationId": "meta_whoami", "x-sm-token": True}
        }
    }
    for op_id, (path, method) in spec.items():
        paths.setdefault(path, {})[method] = {
            "tags": ["Settings"],
            "operationId": op_id,
            "x-sm-token": True,
        }
    target = tmp_path / "settings_openapi.json"
    target.write_text(
        json.dumps({"openapi": "3.1.0", "info": {"title": "t", "version": "1"}, "paths": paths})
    )
    return target


def _field(
    name: str, value: Any, *, secret: bool = False, override: bool = True, **extra: Any
) -> dict[str, Any]:
    return {
        "name": name,
        "value": value,
        "default": "",
        "is_secret": secret,
        "source": "db" if override else "default",
        "db_override": override,
        "type": "str",
        **extra,
    }


SAMPLE_MODULES = {
    "modules": [
        {
            "module_name": "Mail",
            "package": "mail",
            "manage_url": None,
            "fields": [
                _field("smtp_host", "smtp.example.com", default="localhost"),
                _field("smtp_password", "raw-secret-not-mask", secret=True),
                _field("smtp_port", 587, override=False, default=587, type="int"),
            ],
        },
        {
            "module_name": "Branding",
            "package": "branding",
            "manage_url": "/admin/branding",
            "fields": [_field("app_name", "Acme", default="App")],
        },
    ]
}


@pytest.fixture
def settings_cli(make_cli, logged_in, tmp_path):
    schema = _settings_schema(tmp_path)

    def build(handler, *, protected: bool = False):
        cli = make_cli(handler, schema=schema)
        runner = logged_in(cli, protected=protected)
        cli.requests.clear()
        return cli, runner

    return build


def test_settings_list_get_set_unset(settings_cli):
    seen: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, req.url.path, body))
        if req.method == "GET" and req.url.path == "/api/settings/modules":
            return httpx.Response(200, json=SAMPLE_MODULES)
        if req.method == "PUT":
            return httpx.Response(200, json={"ok": True, "changed": list((body or {}).keys())})
        if req.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(404)

    cli, runner = settings_cli(handler)
    listed = runner.invoke(cli, ["settings", "list", "mail", "-o", "json"])
    assert listed.exit_code == 0, listed.output
    rows = json.loads(listed.output)
    assert {r["key"] for r in rows} == {"mail.smtp_host", "mail.smtp_password", "mail.smtp_port"}
    pw = next(r for r in rows if r["key"] == "mail.smtp_password")
    assert pw["value"] == SECRET_MASK

    got = runner.invoke(cli, ["settings", "get", "mail.smtp_host", "-o", "json"])
    assert got.exit_code == 0 and json.loads(got.output)["value"] == "smtp.example.com"

    set_res = runner.invoke(cli, ["settings", "set", "mail.smtp_host", "mx.example.com"])
    assert set_res.exit_code == 0, set_res.output
    assert ("PUT", "/api/settings/modules/mail", {"smtp_host": "mx.example.com"}) in seen

    unset_res = runner.invoke(cli, ["settings", "unset", "mail.smtp_host"])
    assert unset_res.exit_code == 0, unset_res.output
    assert ("DELETE", "/api/settings/modules/mail/smtp_host", None) in seen


def test_settings_export_omits_secrets_writes_0600_and_warns_on_tty(
    settings_cli, tmp_path, monkeypatch
):
    cli, runner = settings_cli(lambda req: httpx.Response(200, json=SAMPLE_MODULES))
    out_file = tmp_path / "exported.json"
    res = runner.invoke(cli, ["settings", "export", "--out", str(out_file)])
    assert res.exit_code == 0, res.output
    assert stat.S_IMODE(out_file.stat().st_mode) == 0o600
    payload = json.loads(out_file.read_text())
    # Secret omitted by is_secret flag (even though value was not SECRET_MASK).
    assert payload["modules"] == {"mail": {"smtp_host": "smtp.example.com"}}
    assert payload["skipped_secrets"] == ["mail.smtp_password"]
    assert payload["skipped_modules"] == ["branding"]

    # TTY warning on stdout export.
    from simple_module_remote.commands.runtime import AppState

    orig_rc = AppState.run_context

    def tty_rc(self, env, explicit):
        rc = orig_rc(self, env, explicit)
        rc.is_tty = True
        return rc

    monkeypatch.setattr(AppState, "run_context", tty_rc)
    tty_res = runner.invoke(cli, ["settings", "export"])
    assert tty_res.exit_code == 0, tty_res.output
    assert "warning: exporting settings to a terminal" in tty_res.output


def test_settings_import_refuses_mask_skips_dedicated_stops_on_failure_and_lists_manual(
    settings_cli, tmp_path
):
    # 1. Refuses SECRET_MASK before sending any request.
    cli, runner = settings_cli(lambda req: httpx.Response(200, json=SAMPLE_MODULES))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"modules": {"mail": {"smtp_password": SECRET_MASK}}}))
    refused = runner.invoke(cli, ["settings", "import", str(bad)])
    assert refused.exit_code == 1
    assert "masked secret" in refused.output
    assert cli.requests == []

    # 2. Applies one module at a time, skips dedicated page, stops on first failure.
    put_order: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=SAMPLE_MODULES)
        if req.method == "PUT":
            pkg = req.url.path.rsplit("/", 1)[-1]
            put_order.append(pkg)
            if pkg == "zmod":
                return httpx.Response(422, json={"detail": "bad value"})
            return httpx.Response(200, json={"ok": True, "changed": []})
        return httpx.Response(404)

    cli2, runner2 = settings_cli(handler)
    good = tmp_path / "good.json"
    good.write_text(
        json.dumps(
            {
                "modules": {
                    "branding": {"app_name": "Acme"},
                    "mail": {"smtp_host": "mx.example.com"},
                    "zmod": {"bad": 1},
                },
                "skipped_secrets": ["mail.smtp_password"],
            }
        )
    )
    failed = runner2.invoke(cli2, ["settings", "import", str(good)])
    assert failed.exit_code == 2
    assert put_order == ["mail", "zmod"]
    assert "skipping branding" in failed.output
    assert "applied before failure: mail" in failed.output

    # 3. Clean import reports applied + Set manually list; dry-run sends no PUTs.
    put_order.clear()
    clean = tmp_path / "clean.json"
    clean.write_text(
        json.dumps(
            {
                "modules": {
                    "branding": {"app_name": "Acme"},
                    "mail": {"smtp_host": "mx.example.com"},
                },
                "skipped_secrets": ["mail.smtp_password"],
            }
        )
    )
    dry = runner2.invoke(cli2, ["settings", "import", str(clean), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert put_order == []
    assert "PUT http://localhost:8000/api/settings/modules/mail" in dry.output
    assert "Set manually:" in dry.output

    ok = runner2.invoke(cli2, ["settings", "import", str(clean)])
    assert ok.exit_code == 0, ok.output
    assert put_order == ["mail"]
    assert "applied: mail" in ok.output
    assert "mail.smtp_password" in ok.output
    assert "branding" in ok.output


def test_settings_diff_between_two_environments(make_cli, tmp_path):
    schema = _settings_schema(tmp_path)
    whoami = {
        "id": "u",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": None,
        "roles": [],
    }
    staging_mods = {
        "modules": [
            {
                "module_name": "Mail",
                "package": "mail",
                "manage_url": None,
                "fields": [_field("smtp_host", "staging.mx"), _field("only_staging", "x")],
            }
        ]
    }
    prod_mods = {
        "modules": [
            {
                "module_name": "Mail",
                "package": "mail",
                "manage_url": None,
                "fields": [_field("smtp_host", "prod.mx"), _field("only_prod", "y")],
            }
        ]
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/_meta/whoami":
            return httpx.Response(200, json=whoami)
        if req.url.host == "staging.example.com":
            return httpx.Response(200, json=staging_mods)
        return httpx.Response(200, json=prod_mods)

    cli = make_cli(handler, schema=schema)
    from click.testing import CliRunner

    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "staging", "--url", "https://staging.example.com"])
    runner.invoke(cli, ["env", "add", "prod", "--url", "https://prod.example.com"])
    runner.invoke(cli, ["--env", "staging", "login", "--token-stdin"], input="tok-s\n")
    runner.invoke(cli, ["--env", "prod", "login", "--token-stdin"], input="tok-p\n")

    diff = runner.invoke(
        cli, ["settings", "diff", "--from", "staging", "--to", "prod", "-o", "json"]
    )
    assert diff.exit_code == 0, diff.output
    rows = {r["key"]: r for r in json.loads(diff.output)}
    assert rows["mail.smtp_host"] == {
        "key": "mail.smtp_host",
        "status": "changed",
        "from": "staging.mx",
        "to": "prod.mx",
    }
    assert rows["mail.only_staging"]["status"] == "removed"
    assert rows["mail.only_prod"]["status"] == "added"
