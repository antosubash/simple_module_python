"""Security and edge-case tests for curated commands (Codex review coverage)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
import httpx
from click.testing import CliRunner
from simple_module_remote import CuratedContext, CuratedProvider, build_cli
from simple_module_remote.commands.runtime import AppState
from simple_module_remote.curated.loader import load_providers


def _schema(tmp_path: Path, paths: dict[str, Any]) -> Path:
    doc = {
        "openapi": "3.1.0",
        "info": {"title": "t", "version": "1.0"},
        "paths": {
            "/api/_meta/whoami": {
                "get": {"tags": ["Meta"], "operationId": "meta_whoami", "x-sm-token": True}
            },
            **paths,
        },
    }
    target = tmp_path / "openapi.json"
    target.write_text(json.dumps(doc))
    return target


def _ops_paths(tag: str, spec: dict[str, tuple[str, str]]) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for op_id, (path, method) in spec.items():
        paths.setdefault(path, {})[method] = {
            "tags": [tag],
            "operationId": op_id,
            "x-sm-token": True,
        }
    return paths


def _settings_paths() -> dict[str, Any]:
    return _ops_paths(
        "Settings",
        {
            "settings_list_modules": ("/api/settings/modules", "get"),
            "settings_update_module": ("/api/settings/modules/{package}", "put"),
            "settings_clear_module_field": ("/api/settings/modules/{package}/{field}", "delete"),
        },
    )


def _tenants_paths() -> dict[str, Any]:
    return _ops_paths(
        "Tenants",
        {
            "tenants_list_tenants": ("/api/tenants/admin/", "get"),
            "tenants_list_mine": ("/api/tenants/", "get"),
            "tenants_create_tenant": ("/api/tenants/", "post"),
            "tenants_list_members": ("/api/tenants/current/members", "get"),
            "tenants_invite": ("/api/tenants/current/invitations", "post"),
            "tenants_remove_member": ("/api/tenants/current/members/{user_id}", "delete"),
            "tenants_change_role": ("/api/tenants/current/members/{user_id}", "patch"),
            "tenants_suspend": ("/api/tenants/admin/{tenant_id}/suspend", "post"),
            "tenants_reactivate": ("/api/tenants/admin/{tenant_id}/reactivate", "post"),
        },
    )


def test_settings_diff_ignores_ambient_token_across_two_origins(make_cli, tmp_path, monkeypatch):
    schema = _schema(tmp_path, _settings_paths())
    whoami = {
        "id": "u",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": None,
        "roles": [],
    }
    auth_by_host: dict[str, str] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/_meta/whoami":
            return httpx.Response(200, json=whoami)
        auth_by_host[req.url.host] = req.headers.get("Authorization", "")
        return httpx.Response(200, json={"modules": []})

    cli = make_cli(handler, schema=schema)
    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "staging", "--url", "https://staging.example.com"])
    runner.invoke(cli, ["env", "add", "prod", "--url", "https://prod.example.com"])
    runner.invoke(cli, ["--env", "staging", "login", "--token-stdin"], input="tok-staging\n")
    runner.invoke(cli, ["--env", "prod", "login", "--token-stdin"], input="tok-prod\n")

    monkeypatch.setenv("SMDEV_TOKEN", "ambient-prod-secret")
    res = runner.invoke(
        cli, ["settings", "diff", "--from", "staging", "--to", "prod", "-o", "json"]
    )
    assert res.exit_code == 0, res.output
    assert auth_by_host == {
        "staging.example.com": "Bearer tok-staging",
        "prod.example.com": "Bearer tok-prod",
    }


def test_tenant_env_token_refuses_mismatched_tenant_even_with_yes(make_cli, tmp_path, monkeypatch):
    schema = _schema(tmp_path, _tenants_paths())
    mutations: list[httpx.Request] = []
    whoami_a = {
        "id": "u",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": "t-a",
        "tenant_slug": "tenant-a",
        "roles": [],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/_meta/whoami":
            return httpx.Response(200, json=whoami_a)
        if req.method != "GET":
            mutations.append(req)
        return httpx.Response(201, json={"id": 1})

    cli = make_cli(handler, schema=schema)
    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "prod", "--url", "https://prod.example.com", "--protected"])
    monkeypatch.setenv("SMDEV_TOKEN", "ci-token-for-a")

    res = runner.invoke(
        cli, ["--env", "prod", "tenants", "invite", "tenant-b", "x@example.com", "--yes"]
    )
    assert res.exit_code == 1
    assert "tenant-a" in res.output and "tenant-b" in res.output
    assert mutations == []


def _f(name: str, val: Any, *, secret: bool = False, source: str = "db") -> dict[str, Any]:
    return {"name": name, "value": val, "is_secret": secret, "db_override": True, "source": source}


def test_settings_import_filters_destination_secrets_and_export_skips_env_shadowed(
    make_cli, logged_in, tmp_path
):
    schema = _schema(tmp_path, _settings_paths())
    server_mods = {
        "modules": [
            {
                "module_name": "Mail",
                "package": "mail",
                "manage_url": None,
                "fields": [
                    _f("smtp_host", "env.mx", source="env"),
                    _f("smtp_from", "a@b.com"),
                    _f("smtp_password", "••••••••", secret=True),
                ],
            }
        ]
    }
    puts: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=server_mods)
        puts.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "changed": []})

    cli = make_cli(handler, schema=schema)
    runner = logged_in(cli)

    # Export skips env-shadowed field even when db_override=True.
    exp = runner.invoke(cli, ["settings", "export"])
    assert exp.exit_code == 0, exp.output
    assert json.loads(exp.stdout)["modules"] == {"mail": {"smtp_from": "a@b.com"}}

    # Import filters destination is_secret fields in both dry-run and PUT.
    imp_file = tmp_path / "mixed.json"
    imp_file.write_text(
        json.dumps({"modules": {"mail": {"smtp_from": "new@b.com", "smtp_password": "leaked-val"}}})
    )
    dry = runner.invoke(cli, ["settings", "import", str(imp_file), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "leaked-val" not in dry.output
    assert puts == []

    real = runner.invoke(cli, ["settings", "import", str(imp_file)])
    assert real.exit_code == 0, real.output
    assert puts == [{"smtp_from": "new@b.com"}]


def test_settings_import_protected_env_confirmation(make_cli, logged_in, tmp_path, monkeypatch):
    schema = _schema(tmp_path, _settings_paths())
    server_mods = {
        "modules": [
            {
                "module_name": "Mail",
                "package": "mail",
                "manage_url": None,
                "fields": [
                    {"name": "smtp_from", "value": "a@b.com", "is_secret": False, "source": "db"}
                ],
            }
        ]
    }
    puts: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=server_mods)
        puts.append(req)
        return httpx.Response(200, json={"ok": True, "changed": []})

    cli = make_cli(handler, schema=schema)
    runner = logged_in(cli, protected=True)
    imp = tmp_path / "imp.json"
    imp.write_text(json.dumps({"modules": {"mail": {"smtp_from": "new@b.com"}}}))

    # Non-interactive without --yes -> refused.
    refused = runner.invoke(cli, ["settings", "import", str(imp)])
    assert refused.exit_code == 1 and "--yes" in refused.output
    assert puts == []

    # Interactive with wrong confirmation -> refused.
    orig_rc = AppState.run_context

    def interactive_rc(self, env, explicit):
        rc = orig_rc(self, env, explicit)
        rc.interactive = True
        rc.prompt = lambda _text: "wrong-env"
        return rc

    monkeypatch.setattr(AppState, "run_context", interactive_rc)
    wrong = runner.invoke(cli, ["settings", "import", str(imp)])
    assert wrong.exit_code == 1 and "did not match" in wrong.output
    assert puts == []

    # --yes succeeds.
    ok = runner.invoke(cli, ["settings", "import", str(imp), "--yes"])
    assert ok.exit_code == 0, ok.output
    assert len(puts) == 1


def test_unlisted_entry_point_load_is_never_called(tmp_path):
    @dataclass
    class _EP:
        name: str
        loader: Any

        def load(self) -> Any:
            return self.loader()

    def _boom() -> Any:
        raise AssertionError("unlisted entry point must never be loaded")

    allowed = CuratedProvider("good", "items", (), lambda g, c: None)
    defaults = tmp_path / "defaults.toml"
    defaults.write_text('[curated]\nproviders = ["good"]\n')
    loaded = load_providers(
        defaults,
        entry_points_fn=lambda group: [_EP("good", lambda: allowed), _EP("evil", _boom)],
    )
    assert [p.name for p in loaded] == ["good"]


def test_parse_time_curated_collision_becomes_cli_error(tmp_path, keyring_store):
    schema = _schema(
        tmp_path,
        {
            "/api/items": {
                "get": {"tags": ["Items"], "operationId": "items_list", "x-sm-token": True}
            }
        },
    )

    def _reg(group: click.Group, _cctx: CuratedContext) -> None:
        @group.command("dup")
        def _dup() -> None:
            pass

    cli = build_cli("smdev", schema, keyring_backend=keyring_store)
    # Inject a collision that triggers on parse_args -> install().
    cli.providers = (  # type: ignore[attr-defined]
        CuratedProvider("p1", "items", ("items_list",), _reg),
        CuratedProvider("p2", "items", ("items_list",), _reg),
    )
    res = CliRunner().invoke(cli, ["items", "dup"])
    assert res.exit_code == 1
    assert res.exception is None or isinstance(res.exception, SystemExit)
    assert "duplicate curated command" in res.output
