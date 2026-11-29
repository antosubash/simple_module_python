"""Request-based invite and companion verification links (#1126, #1136)."""

import pytest
from simple_module_db import independent_session
from users.accounts.db_adapter import UserDatabaseWithRoles
from users.accounts.manager import UserManager
from users.admin.service import UserService
from users.mailer import current_mail_origin
from users.models import OAuthAccount, User

_ADMIN = "/api/users/admin"


def _clear_configured_origins(users_app, allowlist: list[str]) -> None:
    users_app.state.users.settings.base_url = ""
    users_app.state.host.settings.public_base_url = ""
    users_app.state.host.settings.forwarded_host_allowlist = allowlist


@pytest.mark.parametrize("bulk", [False, True])
async def test_invite_and_resend_use_allowlisted_request_origin(
    admin_client, users_app, captured_mail, caplog, bulk
):
    """Single and bulk HTTP invites carry the allowlisted origin to both invite and verify mail."""
    _clear_configured_origins(users_app, ["app.example"])
    origin = "https://app.example"
    email = "allowlisted@example.com"
    if bulk:
        response = await admin_client.post(
            f"{origin}{_ADMIN}/invite/bulk", json={"emails": [email]}
        )
        assert response.status_code == 200, response.text
        assert response.json()["results"][0]["status"] == "sent"
        users = await admin_client.get(f"{origin}{_ADMIN}", params={"q": email})
        user_id = next(user["id"] for user in users.json() if user["email"] == email)
    else:
        response = await admin_client.post(f"{origin}{_ADMIN}/invite", json={"email": email})
        assert response.status_code == 201, response.text
        user_id = response.json()["id"]

    initial = captured_mail.to(email)
    invite_msgs = [m for m in initial if f"{origin}/users/invite/accept?token=" in m.text]
    verify_msgs = [m for m in initial if f"{origin}/users/verify?token=" in m.text]
    assert len(invite_msgs) == 1
    assert len(verify_msgs) == 1

    response = await admin_client.post(f"{origin}{_ADMIN}/{user_id}/resend-invite")
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "sent"
    all_messages = captured_mail.to(email)
    assert len(all_messages) == 3
    assert sum(f"{origin}/users/invite/accept?token=" in msg.text for msg in all_messages) == 2
    assert sum(f"{origin}/users/verify?token=" in msg.text for msg in all_messages) == 1
    assert current_mail_origin() is None
    assert not [r for r in caplog.records if r.name == "users.mailer.templated"]


@pytest.mark.parametrize("bulk", [False, True])
async def test_invite_with_unallowlisted_host_skips_both_emails(
    admin_client, users_app, captured_mail, caplog, bulk
):
    """An unallowlisted request host skips both invitation and companion verification mail."""
    _clear_configured_origins(users_app, ["app.example"])
    origin = "https://evil.example"
    email = "unallowlisted@example.com"
    if bulk:
        response = await admin_client.post(
            f"{origin}{_ADMIN}/invite/bulk", json={"emails": [email]}
        )
        assert response.status_code == 200, response.text
        assert response.json()["results"][0]["status"] == "link"
    else:
        response = await admin_client.post(f"{origin}{_ADMIN}/invite", json={"email": email})
        assert response.status_code == 201, response.text

    assert captured_mail.to(email) == []
    assert current_mail_origin() is None
    errors = [r for r in caplog.records if r.name == "users.mailer.templated"]
    assert errors
    assert all(r.levelname == "ERROR" for r in errors)


async def test_non_http_invite_without_configured_origin_skips_verification(
    users_app, captured_mail, caplog
):
    """Background/CLI invites (request=None) still require a configured origin for verify mail."""
    _clear_configured_origins(users_app, ["app.example"])
    email = "cli-invite@example.com"
    async with independent_session(users_app) as db:
        manager = UserManager(
            UserDatabaseWithRoles(db, User, OAuthAccount),
            users_app.state.users.mailer,
            users_app.state.users.settings,
            users_app.state.users.token_secrets,
        )
        service = UserService(db, manager, users_app, request=None)
        await service.invite(email, None, [])

    assert captured_mail.to(email) == []
    assert current_mail_origin() is None
    errors = [r for r in caplog.records if r.name == "users.mailer.templated"]
    assert len(errors) == 1
    assert errors[0].levelname == "ERROR"


async def test_interleaved_invites_keep_origins_isolated_and_reset_on_error(
    admin_client, users_app, captured_mail, monkeypatch
):
    """Distinct request origins do not leak across invites, even when a send raises."""
    _clear_configured_origins(users_app, ["one.example", "two.example"])
    first = await admin_client.post(
        f"https://one.example{_ADMIN}/invite", json={"email": "first@example.com"}
    )
    second = await admin_client.post(
        f"https://two.example{_ADMIN}/invite", json={"email": "second@example.com"}
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    first_verify = [
        m for m in captured_mail.to("first@example.com") if "/users/verify?token=" in m.text
    ]
    second_verify = [
        m for m in captured_mail.to("second@example.com") if "/users/verify?token=" in m.text
    ]
    assert len(first_verify) == 1
    assert "https://one.example/users/verify?token=" in first_verify[0].text
    assert len(second_verify) == 1
    assert "https://two.example/users/verify?token=" in second_verify[0].text

    observed_after_error: list[str | None] = []
    real_send_invite = users_app.state.users.mailer.send_invite

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("smtp down")

    async def _spy_send_invite(*args, **kwargs):
        observed_after_error.append(current_mail_origin())
        return await real_send_invite(*args, **kwargs)

    monkeypatch.setattr(users_app.state.users.mailer, "send_verification", _boom)
    monkeypatch.setattr(users_app.state.users.mailer, "send_invite", _spy_send_invite)
    third = await admin_client.post(
        f"https://one.example{_ADMIN}/invite", json={"email": "boom@example.com"}
    )
    assert third.status_code == 201, third.text
    assert observed_after_error == [None]
    assert current_mail_origin() is None
