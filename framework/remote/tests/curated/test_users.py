"""Unit tests for the first-party ``users`` curated commands."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from simple_module_remote.curated.users import USERS_REQUIRED_OPS

ADA_ID = str(uuid.uuid4())
BOB_ID = str(uuid.uuid4())
LINK_ID = str(uuid.uuid4())


def _users_schema(tmp_path: Path) -> Path:
    spec = {
        "users_admin_list_users": ("/api/users/admin", "get"),
        "users_admin_get_user": ("/api/users/admin/{user_id}", "get"),
        "users_admin_invite_user": ("/api/users/admin/invite", "post"),
        "users_admin_bulk_invite": ("/api/users/admin/invite/bulk", "post"),
        "users_admin_disable_user": ("/api/users/admin/{user_id}/disable", "patch"),
        "users_admin_enable_user": ("/api/users/admin/{user_id}/enable", "patch"),
        "users_admin_unlock_user": ("/api/users/admin/{user_id}/unlock", "patch"),
        "users_admin_set_roles": ("/api/users/admin/{user_id}/roles", "put"),
        "users_admin_reset_password_link": (
            "/api/users/admin/{user_id}/reset-password-link",
            "post",
        ),
        "users_admin_list_linked_sign_ins": ("/api/users/admin/{user_id}/linked-sign-ins", "get"),
        "users_admin_unlink_sign_in_api": (
            "/api/users/admin/{user_id}/linked-sign-ins/{link_id}",
            "delete",
        ),
    }
    assert set(spec) == set(USERS_REQUIRED_OPS)
    paths: dict[str, Any] = {
        "/api/_meta/whoami": {
            "get": {"tags": ["Meta"], "operationId": "meta_whoami", "x-sm-token": True}
        }
    }
    for op_id, (path, method) in spec.items():
        paths.setdefault(path, {})[method] = {
            "tags": ["Users"],
            "operationId": op_id,
            "x-sm-token": True,
        }
    target = tmp_path / "users_openapi.json"
    target.write_text(
        json.dumps({"openapi": "3.1.0", "info": {"title": "t", "version": "1"}, "paths": paths})
    )
    return target


@pytest.fixture
def users_cli(make_cli, logged_in, tmp_path):
    schema = _users_schema(tmp_path)

    def build(handler, *, protected: bool = False):
        cli = make_cli(handler, schema=schema)
        runner = logged_in(cli, protected=protected)
        cli.requests.clear()
        return cli, runner

    return build


def test_users_list_filters_and_formats(users_cli):
    rows = [{"id": ADA_ID, "email": "ada@example.com", "roles": ["admin"]}]
    cli, runner = users_cli(lambda req: httpx.Response(200, json=rows))

    res = runner.invoke(cli, ["users", "list", "--search", "ada", "--role", "admin", "-q"])
    assert res.exit_code == 0, res.output
    assert res.output.strip() == ADA_ID
    assert cli.requests[0].url.params["q"] == "ada"
    assert cli.requests[0].url.params["role"] == "admin"


def test_users_show_by_uuid_and_email_and_errors(users_cli):
    ada = {"id": ADA_ID, "email": "ada@example.com", "full_name": "Ada"}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/users/admin":
            q = req.url.params.get("q", "")
            if q == "ada@example.com":
                return httpx.Response(200, json=[ada])
            if q == "dup@example.com":
                return httpx.Response(
                    200,
                    json=[
                        {"id": ADA_ID, "email": "dup@example.com"},
                        {"id": BOB_ID, "email": "dup@example.com"},
                    ],
                )
            return httpx.Response(200, json=[])
        if req.url.path == f"/api/users/admin/{ADA_ID}":
            return httpx.Response(200, json=ada)
        return httpx.Response(404)

    cli, runner = users_cli(handler)
    by_id = runner.invoke(cli, ["users", "show", ADA_ID, "-o", "json"])
    assert by_id.exit_code == 0, by_id.output
    assert json.loads(by_id.output)["id"] == ADA_ID

    by_email = runner.invoke(cli, ["users", "show", "ada@example.com", "-o", "json"])
    assert by_email.exit_code == 0, by_email.output
    assert json.loads(by_email.output)["email"] == "ada@example.com"

    missing = runner.invoke(cli, ["users", "show", "nobody@example.com"])
    assert missing.exit_code == 5
    assert "no user found" in missing.output

    ambig = runner.invoke(cli, ["users", "show", "dup@example.com"])
    assert ambig.exit_code == 1
    assert "ambiguous" in ambig.output


def test_users_invite_and_bulk_invite(users_cli, tmp_path):
    bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(201, json={"id": ADA_ID, "email": "ada@example.com"})

    cli, runner = users_cli(handler)
    res = runner.invoke(
        cli,
        [
            "users",
            "invite",
            "ada@example.com",
            "--role",
            "admin",
            "--role",
            "editor",
            "--name",
            "Ada",
        ],
    )
    assert res.exit_code == 0, res.output
    assert bodies[-1] == {
        "email": "ada@example.com",
        "full_name": "Ada",
        "role_names": ["admin", "editor"],
    }

    csv_header = tmp_path / "with_header.csv"
    csv_header.write_text("name,email\nAda,ada@example.com\nBob,bob@example.com\n")
    bulk = runner.invoke(cli, ["users", "invite-bulk", str(csv_header), "--role", "user"])
    assert bulk.exit_code == 0, bulk.output
    assert bodies[-1] == {"emails": ["ada@example.com", "bob@example.com"], "role_names": ["user"]}

    csv_plain = tmp_path / "plain.csv"
    csv_plain.write_text("one@example.com\ntwo@example.com\n")
    bulk2 = runner.invoke(cli, ["users", "invite-bulk", str(csv_plain)])
    assert bulk2.exit_code == 0, bulk2.output
    assert bodies[-1] == {"emails": ["one@example.com", "two@example.com"]}


def test_users_mutations_and_sign_ins(users_cli):
    seen: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, req.url.path, body))
        if req.url.path == "/api/users/admin":
            return httpx.Response(200, json=[{"id": ADA_ID, "email": "ada@example.com"}])
        if req.url.path.endswith("/linked-sign-ins"):
            return httpx.Response(
                200,
                json={
                    "linked_sign_ins": [{"id": LINK_ID, "provider": "google"}],
                    "has_duplicate_linked_sign_ins": False,
                },
            )
        if req.method == "DELETE":
            return httpx.Response(204)
        if req.url.path.endswith("/reset-password-link"):
            return httpx.Response(200, json={"link": "https://app.example/reset?t=1"})
        return httpx.Response(200, json={"id": ADA_ID, "email": "ada@example.com"})

    cli, runner = users_cli(handler)
    assert runner.invoke(cli, ["users", "disable", "ada@example.com"]).exit_code == 0
    assert runner.invoke(cli, ["users", "enable", ADA_ID]).exit_code == 0
    assert runner.invoke(cli, ["users", "unlock", ADA_ID]).exit_code == 0
    assert runner.invoke(cli, ["users", "set-roles", ADA_ID, "admin", "editor"]).exit_code == 0
    assert runner.invoke(cli, ["users", "reset-link", ADA_ID]).exit_code == 0
    si = runner.invoke(cli, ["users", "sign-ins", ADA_ID, "-q"])
    assert si.exit_code == 0 and si.output.strip() == LINK_ID
    assert runner.invoke(cli, ["users", "unlink-sign-in", ADA_ID, LINK_ID]).exit_code == 0

    methods_paths = [(m, p) for m, p, _ in seen]
    assert ("PATCH", f"/api/users/admin/{ADA_ID}/disable") in methods_paths
    assert ("PATCH", f"/api/users/admin/{ADA_ID}/enable") in methods_paths
    assert ("PATCH", f"/api/users/admin/{ADA_ID}/unlock") in methods_paths
    assert ("PUT", f"/api/users/admin/{ADA_ID}/roles", {"role_names": ["admin", "editor"]}) in seen
    assert ("POST", f"/api/users/admin/{ADA_ID}/reset-password-link") in methods_paths
    assert ("DELETE", f"/api/users/admin/{ADA_ID}/linked-sign-ins/{LINK_ID}") in methods_paths


def test_users_protected_env_and_dry_run(users_cli):
    cli, runner = users_cli(lambda req: httpx.Response(200, json={"id": ADA_ID}), protected=True)

    dry = runner.invoke(cli, ["users", "disable", ADA_ID, "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert f"PATCH http://localhost:8000/api/users/admin/{ADA_ID}/disable" in dry.output
    assert cli.requests == []

    refused = runner.invoke(cli, ["users", "disable", ADA_ID])
    assert refused.exit_code == 1
    assert "--yes" in refused.output
    assert cli.requests == []

    allowed = runner.invoke(cli, ["users", "disable", ADA_ID, "--yes"])
    assert allowed.exit_code == 0, allowed.output
    assert len(cli.requests) == 1
