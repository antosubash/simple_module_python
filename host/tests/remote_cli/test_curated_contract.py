"""In-process contract tests: curated users, settings, and tenants against the dev host."""

from __future__ import annotations

import json
import stat
import uuid


async def _ready(smdev, make_actor):
    admin = await make_actor()
    await smdev.add_env()
    login = await smdev.login(await smdev.token_for(admin))
    assert login.exit_code == 0, login.output
    smdev.transport.requests.clear()
    return admin


async def test_curated_users_contract(smdev, make_actor, make_user):
    await _ready(smdev, make_actor)
    user_id, email = await make_user()

    listed = await smdev.run("--env", "local", "users", "list", "--search", email, "-o", "json")
    assert listed.exit_code == 0, listed.output
    assert any(r["id"] == user_id for r in json.loads(listed.output))

    shown = await smdev.run("--env", "local", "users", "show", email, "-o", "json")
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.output)["id"] == user_id

    disabled = await smdev.run("--env", "local", "users", "disable", email, "-o", "json")
    assert disabled.exit_code == 0, disabled.output
    assert json.loads(disabled.stdout)["is_active"] is False

    enabled = await smdev.run("--env", "local", "users", "enable", user_id, "-o", "json")
    assert enabled.exit_code == 0, enabled.output
    assert json.loads(enabled.stdout)["is_active"] is True

    unlocked = await smdev.run("--env", "local", "users", "unlock", user_id, "-o", "json")
    assert unlocked.exit_code == 0, unlocked.output

    roles = await smdev.run("--env", "local", "users", "set-roles", email, "user", "-o", "json")
    assert roles.exit_code == 0, roles.output
    assert "user" in json.loads(roles.stdout)["roles"]

    reset = await smdev.run("--env", "local", "users", "reset-link", user_id, "-o", "json")
    assert reset.exit_code == 0, reset.output
    assert "link" in json.loads(reset.stdout)

    sign_ins = await smdev.run("--env", "local", "users", "sign-ins", user_id, "-o", "json")
    assert sign_ins.exit_code == 0, sign_ins.output
    assert json.loads(sign_ins.stdout) == []


async def test_curated_settings_contract(smdev, make_actor, tmp_path):
    await _ready(smdev, make_actor)

    listed = await smdev.run("--env", "local", "settings", "list", "mail", "-o", "json")
    assert listed.exit_code == 0, listed.output
    rows = json.loads(listed.stdout)
    assert any(r["key"] == "mail.smtp_host" for r in rows)

    set_res = await smdev.run(
        "--env", "local", "settings", "set", "mail.smtp_host", "mx.example.com"
    )
    assert set_res.exit_code == 0, set_res.output

    got = await smdev.run("--env", "local", "settings", "get", "mail.smtp_host", "-o", "json")
    assert got.exit_code == 0, got.output
    assert json.loads(got.stdout)["value"] == "mx.example.com"

    export_file = tmp_path / "settings.json"
    exp = await smdev.run("--env", "local", "settings", "export", "mail", "--out", str(export_file))
    assert exp.exit_code == 0, exp.output
    assert stat.S_IMODE(export_file.stat().st_mode) == 0o600
    exported = json.loads(export_file.read_text())
    assert exported["modules"]["mail"]["smtp_host"] == "mx.example.com"

    unset_res = await smdev.run("--env", "local", "settings", "unset", "mail.smtp_host")
    assert unset_res.exit_code == 0, unset_res.output

    imp = await smdev.run("--env", "local", "settings", "import", str(export_file))
    assert imp.exit_code == 0, imp.output
    assert "applied: mail" in imp.output

    got_after = await smdev.run("--env", "local", "settings", "get", "mail.smtp_host", "-o", "json")
    assert got_after.exit_code == 0 and json.loads(got_after.stdout)["value"] == "mx.example.com"


async def test_curated_tenants_contract(smdev, make_actor):
    admin = await _ready(smdev, make_actor)

    listed = await smdev.run("--env", "local", "tenants", "list", "-o", "json")
    assert listed.exit_code == 0, listed.output
    assert any(t["id"] == admin.tenant_id for t in json.loads(listed.stdout))

    shown = await smdev.run("--env", "local", "tenants", "show", admin.tenant_id, "-o", "json")
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.stdout)["id"] == admin.tenant_id

    slug = f"curated-{uuid.uuid4().hex[:6]}"
    created = await smdev.run(
        "--env", "local", "tenants", "create", "Curated Org", "--slug", slug, "-o", "json"
    )
    assert created.exit_code == 0, created.output
    new_id = json.loads(created.stdout)["id"]

    suspended = await smdev.run("--env", "local", "tenants", "suspend", slug, "-o", "json")
    assert suspended.exit_code == 0, suspended.output
    assert json.loads(suspended.stdout)["status"] == "suspended"

    reactivated = await smdev.run("--env", "local", "tenants", "reactivate", new_id, "-o", "json")
    assert reactivated.exit_code == 0, reactivated.output
    assert json.loads(reactivated.stdout)["status"] == "active"

    members = await smdev.run("--env", "local", "tenants", "members", admin.tenant_id, "-o", "json")
    assert members.exit_code == 0, members.output
    assert any(m["email"] == admin.email for m in json.loads(members.stdout)["items"])

    invited = await smdev.run(
        "--env",
        "local",
        "tenants",
        "invite",
        admin.tenant_id,
        f"inv-{uuid.uuid4().hex[:6]}@example.com",
        "--role",
        "member",
        "-o",
        "json",
    )
    assert invited.exit_code == 0, invited.output
    assert "token" in json.loads(invited.stdout)
