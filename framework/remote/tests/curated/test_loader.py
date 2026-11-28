"""Unit tests for curated provider gating, attribution, raw fallback, and allowlist loading."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import click
import httpx
import pytest
from click.testing import CliRunner
from simple_module_remote import CuratedContext, CuratedError, CuratedProvider, build_cli
from simple_module_remote.commands.generated import operation_command
from simple_module_remote.commands.runtime import AppState
from simple_module_remote.curated.loader import apply_curated_providers, load_providers
from simple_module_remote.curated.tenants import TENANTS_REQUIRED_OPS
from simple_module_remote.generate.tree import build_groups


def _op(tag: str, op_id: str, *, method: str = "get", token: bool = True) -> dict[str, Any]:
    return {method: {"tags": [tag], "operationId": op_id, "x-sm-token": token}}


def _schema_with(paths: dict[str, Any]) -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {"title": "t", "version": "1.0"},
        "paths": {
            "/api/_meta/whoami": _op("Meta", "meta_whoami"),
            **paths,
        },
    }


def _tenants_paths(
    *,
    drop: set[str] | frozenset[str] = frozenset(),
    non_token: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    spec = {
        "tenants_list_tenants": ("/api/tenants/admin/", "get"),
        "tenants_list_mine": ("/api/tenants/", "get"),
        "tenants_create_tenant": ("/api/tenants/", "post"),
        "tenants_list_members": ("/api/tenants/current/members", "get"),
        "tenants_invite": ("/api/tenants/current/invitations", "post"),
        "tenants_remove_member": ("/api/tenants/current/members/{user_id}", "delete"),
        "tenants_change_role": ("/api/tenants/current/members/{user_id}", "patch"),
        "tenants_suspend": ("/api/tenants/admin/{tenant_id}/suspend", "post"),
        "tenants_reactivate": ("/api/tenants/admin/{tenant_id}/reactivate", "post"),
    }
    paths: dict[str, Any] = {}
    for op_id, (path, method) in spec.items():
        if op_id in drop:
            continue
        paths.setdefault(path, {})[method] = {
            "tags": ["Tenants"],
            "operationId": op_id,
            "x-sm-token": op_id not in non_token,
        }
    return paths


@dataclass
class _FakeEP:
    name: str
    target: Any

    def load(self) -> Any:
        return self.target


def test_missing_op_hides_provider_and_doctor_reports_why(tmp_path, keyring_store):
    doc = _schema_with(_tenants_paths(drop={"tenants_suspend"}))
    schema = tmp_path / "openapi.json"
    schema.write_text(json.dumps(doc))
    whoami = {
        "id": "u",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": None,
        "roles": [],
    }
    cli = build_cli(
        "smdev",
        schema,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=whoami)),
        keyring_backend=keyring_store,
    )
    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "dev", "--url", "http://localhost:8000"])
    runner.invoke(cli, ["env", "use", "dev"])
    runner.invoke(cli, ["login", "--token-stdin"], input="tok\n")

    # Curated `tenants show` is absent because `tenants` provider was hidden.
    show = runner.invoke(cli, ["tenants", "show", "--help"])
    assert show.exit_code != 0

    doc_res = runner.invoke(cli, ["doctor"])
    assert doc_res.exit_code == 0, doc_res.output
    assert "curated tenants (hidden)" in doc_res.output
    assert "tenants_suspend" in doc_res.output


def test_non_token_op_hides_provider_and_doctor_reports_why(tmp_path, keyring_store):
    doc = _schema_with(_tenants_paths(non_token={"tenants_reactivate"}))
    schema = tmp_path / "openapi.json"
    schema.write_text(json.dumps(doc))
    whoami = {
        "id": "u",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": None,
        "roles": [],
    }
    cli = build_cli(
        "smdev",
        schema,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=whoami)),
        keyring_backend=keyring_store,
    )
    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "dev", "--url", "http://localhost:8000"])
    runner.invoke(cli, ["env", "use", "dev"])
    runner.invoke(cli, ["login", "--token-stdin"], input="tok\n")

    doc_res = runner.invoke(cli, ["doctor"])
    assert doc_res.exit_code == 0, doc_res.output
    assert "curated tenants (hidden)" in doc_res.output
    assert "not token-capable" in doc_res.output
    assert "tenants_reactivate" in doc_res.output


def test_curated_replaces_generated_and_raw_preserves_generated_and_shows_provider(
    tmp_path, keyring_store
):
    doc = _schema_with(_tenants_paths())
    schema = tmp_path / "openapi.json"
    schema.write_text(json.dumps(doc))
    cli = build_cli(
        "smdev",
        schema,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
        keyring_backend=keyring_store,
    )
    runner = CliRunner()
    curated_help = runner.invoke(cli, ["tenants", "invite", "--help"])
    assert curated_help.exit_code == 0, curated_help.output
    assert "Provider: tenants" in curated_help.output
    assert "TENANT EMAIL" in curated_help.output

    raw_help = runner.invoke(cli, ["raw", "tenants", "invite", "--help"])
    assert raw_help.exit_code == 0, raw_help.output
    assert "Provider: tenants" not in raw_help.output
    assert "POST /api/tenants/current/invitations" in raw_help.output


def test_third_party_provider_requires_defaults_allowlist(tmp_path):
    def _reg(group: click.Group, _cctx: CuratedContext) -> None:
        @group.command("ping", help="Custom ping.")
        def _ping() -> None:
            click.echo("pong")

    custom = CuratedProvider(
        name="acme", tag="items", required_operations=("items_list",), register=_reg
    )
    eps = [_FakeEP("acme", lambda: custom)]

    # Not listed in defaults.toml -> not loaded.
    defaults_empty = tmp_path / "empty.toml"
    defaults_empty.write_text('[env.local]\nurl = "http://localhost:8000"\n')
    loaded_empty = load_providers(defaults_empty, entry_points_fn=lambda group: eps)
    assert loaded_empty == []

    # Listed in defaults.toml -> loaded.
    defaults_allow = tmp_path / "allow.toml"
    defaults_allow.write_text('[curated]\nproviders = ["acme"]\n')
    loaded = load_providers(defaults_allow, entry_points_fn=lambda group: eps)
    assert [p.name for p in loaded] == ["acme"]


def test_missing_allowlisted_provider_raises(tmp_path):
    defaults = tmp_path / "defaults.toml"
    defaults.write_text('[curated]\nproviders = ["ghost"]\n')
    with pytest.raises(CuratedError, match="not installed"):
        load_providers(defaults, entry_points_fn=lambda group: [])


def test_duplicate_provider_name_raises(tmp_path):
    def _reg(group: click.Group, _cctx: CuratedContext) -> None:
        pass

    p1 = CuratedProvider("dup", "items", (), _reg)
    p2 = CuratedProvider("dup", "items", (), _reg)
    with pytest.raises(CuratedError, match="duplicate curated provider name"):
        load_providers(None, builtins=(p1, p2))

    # Duplicate entry point for same allowlisted name.
    defaults = tmp_path / "defaults.toml"
    defaults.write_text('[curated]\nproviders = ["ext"]\n')
    eps = [_FakeEP("ext", lambda: p1), _FakeEP("ext", lambda: p2)]
    with pytest.raises(CuratedError, match="duplicate curated provider entry point"):
        load_providers(defaults, entry_points_fn=lambda group: eps)


def test_duplicate_curated_command_across_providers_raises(tmp_path):
    doc = _schema_with({"/api/items": _op("Items", "items_list")})
    groups = build_groups(doc, operation_command)
    state = AppState(
        cli="smdev", version="1", schema_path=tmp_path / "s.json", defaults_path=None, root=doc
    )

    def _reg(group: click.Group, _cctx: CuratedContext) -> None:
        @group.command("hello")
        def _hello() -> None:
            pass

    p1 = CuratedProvider("p1", "items", ("items_list",), _reg)
    p2 = CuratedProvider("p2", "items", ("items_list",), _reg)
    with pytest.raises(CuratedError, match="duplicate curated command 'items hello'"):
        apply_curated_providers(groups, doc, (p1, p2), state)
    assert TENANTS_REQUIRED_OPS  # sanity import check
