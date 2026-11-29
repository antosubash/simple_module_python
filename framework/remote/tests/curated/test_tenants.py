"""Unit tests for the first-party ``tenants`` curated commands."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from simple_module_remote.curated.tenants import TENANTS_REQUIRED_OPS

TENANT_ID = str(uuid.uuid4())
MEMBER_ID = str(uuid.uuid4())


def _tenants_schema(tmp_path: Path) -> Path:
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
    assert set(spec) == set(TENANTS_REQUIRED_OPS)
    paths: dict[str, Any] = {
        "/api/_meta/whoami": {
            "get": {"tags": ["Meta"], "operationId": "meta_whoami", "x-sm-token": True}
        }
    }
    for op_id, (path, method) in spec.items():
        paths.setdefault(path, {})[method] = {
            "tags": ["Tenants"],
            "operationId": op_id,
            "x-sm-token": True,
        }
    target = tmp_path / "tenants_openapi.json"
    target.write_text(
        json.dumps({"openapi": "3.1.0", "info": {"title": "t", "version": "1"}, "paths": paths})
    )
    return target


@pytest.fixture
def tenants_cli(make_cli, tmp_path):
    schema = _tenants_schema(tmp_path)
    whoami = {
        "id": "u1",
        "email": "admin@example.com",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": TENANT_ID,
        "tenant_slug": "acme",
        "roles": [],
    }

    def build(handler, *, protected: bool = False):
        def wrapped(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/_meta/whoami":
                return httpx.Response(200, json=whoami)
            return handler(req)

        cli = make_cli(wrapped, schema=schema)
        from click.testing import CliRunner

        runner = CliRunner()
        args = ["env", "add", "dev", "--url", "http://localhost:8000"]
        if protected:
            args.append("--protected")
        runner.invoke(cli, args)
        runner.invoke(cli, ["env", "use", "dev"])
        runner.invoke(cli, ["login", "--token-stdin"], input="tok\n")
        cli.requests.clear()
        return cli, runner

    return build


def test_tenants_list_show_create(tenants_cli):
    acme = {"id": TENANT_ID, "slug": "acme", "name": "Acme", "status": "active"}
    seen: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, req.url.path, body))
        if req.method == "GET" and req.url.path in ("/api/tenants/admin/", "/api/tenants/"):
            return httpx.Response(200, json=[acme])
        if req.method == "POST" and req.url.path == "/api/tenants/":
            return httpx.Response(201, json={**acme, "role": "owner"})
        return httpx.Response(404)

    cli, runner = tenants_cli(handler)
    listed = runner.invoke(cli, ["tenants", "list", "-o", "json"])
    assert listed.exit_code == 0 and json.loads(listed.output)[0]["slug"] == "acme"

    shown = runner.invoke(cli, ["tenants", "show", "acme", "-o", "json"])
    assert shown.exit_code == 0 and json.loads(shown.output)["id"] == TENANT_ID

    created = runner.invoke(cli, ["tenants", "create", "Beta", "--slug", "beta", "-o", "json"])
    assert created.exit_code == 0
    assert ("POST", "/api/tenants/", {"name": "Beta", "slug": "beta"}) in seen


def test_tenants_members_invite_remove_set_role_suspend_reactivate(tenants_cli):
    acme = {"id": TENANT_ID, "slug": "acme", "name": "Acme", "status": "active"}
    seen: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, req.url.path, body))
        if req.url.path == "/api/tenants/admin/":
            return httpx.Response(200, json=[acme])
        if req.url.path == "/api/tenants/current/members" and req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "items": [{"user_id": MEMBER_ID, "email": "bob@example.com", "role": "member"}],
                    "total": 1,
                    "page": 1,
                    "per_page": 100,
                    "pages": 1,
                },
            )
        if req.url.path == "/api/tenants/current/invitations":
            return httpx.Response(201, json={"id": 1, "email": "new@example.com", "role": "member"})
        if req.url.path == f"/api/tenants/current/members/{MEMBER_ID}":
            if req.method == "DELETE":
                return httpx.Response(204)
            return httpx.Response(200, json={"user_id": MEMBER_ID, "role": "admin"})
        if req.url.path.endswith("/suspend"):
            return httpx.Response(200, json={**acme, "status": "suspended"})
        if req.url.path.endswith("/reactivate"):
            return httpx.Response(200, json={**acme, "status": "active"})
        return httpx.Response(404)

    cli, runner = tenants_cli(handler)
    assert runner.invoke(cli, ["tenants", "members", "acme", "-o", "json"]).exit_code == 0
    assert (
        runner.invoke(
            cli, ["tenants", "invite", "acme", "new@example.com", "--role", "admin"]
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(cli, ["tenants", "set-role", "acme", "bob@example.com", "admin"]).exit_code
        == 0
    )
    assert (
        runner.invoke(cli, ["tenants", "remove-member", "acme", "bob@example.com"]).exit_code == 0
    )
    assert runner.invoke(cli, ["tenants", "suspend", "acme"]).exit_code == 0
    assert runner.invoke(cli, ["tenants", "reactivate", TENANT_ID]).exit_code == 0

    assert (
        "POST",
        "/api/tenants/current/invitations",
        {"email": "new@example.com", "role": "admin"},
    ) in seen
    assert ("PATCH", f"/api/tenants/current/members/{MEMBER_ID}", {"role": "admin"}) in seen
    assert ("DELETE", f"/api/tenants/current/members/{MEMBER_ID}", None) in seen
    assert ("POST", f"/api/tenants/admin/{TENANT_ID}/suspend", None) in seen
    assert ("POST", f"/api/tenants/admin/{TENANT_ID}/reactivate", None) in seen


def test_tenants_protected_env_and_dry_run(tenants_cli):
    cli, runner = tenants_cli(
        lambda req: httpx.Response(200, json={"id": TENANT_ID, "status": "suspended"}),
        protected=True,
    )
    dry = runner.invoke(cli, ["tenants", "suspend", TENANT_ID, "--dry-run"])
    assert dry.exit_code == 0
    assert f"POST http://localhost:8000/api/tenants/admin/{TENANT_ID}/suspend" in dry.output
    assert cli.requests == []

    refused = runner.invoke(cli, ["tenants", "suspend", TENANT_ID])
    assert refused.exit_code == 1 and "--yes" in refused.output
    assert cli.requests == []

    ok = runner.invoke(cli, ["tenants", "suspend", TENANT_ID, "--yes"])
    assert ok.exit_code == 0 and len(cli.requests) == 1
