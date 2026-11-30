"""Schema bounds for full_name across users input models (#1282)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from users.contracts.schemas import (
    MAX_FULL_NAME_LENGTH,
    AcceptInviteRequest,
    SelfProfileUpdate,
    UserAdminCreate,
    UserCreate,
    UserDetailsUpdate,
    UserInvite,
    UserUpdate,
)


@pytest.mark.parametrize(
    ("schema_cls", "base_payload"),
    [
        (SelfProfileUpdate, {}),
        (UserUpdate, {}),
        (UserCreate, {"email": "a@example.com", "password": "Password1!"}),
        (UserInvite, {"email": "a@example.com"}),
        (UserAdminCreate, {"email": "a@example.com", "password": "Password1!"}),
        (UserDetailsUpdate, {"email": "a@example.com"}),
        (AcceptInviteRequest, {"token": "tok", "password": "Password1!"}),
    ],
)
def test_full_name_enforces_max_length(schema_cls, base_payload):
    ok = schema_cls(**base_payload, full_name="a" * MAX_FULL_NAME_LENGTH)
    assert len(ok.full_name) == MAX_FULL_NAME_LENGTH

    with pytest.raises(ValidationError) as exc_info:
        schema_cls(**base_payload, full_name="a" * (MAX_FULL_NAME_LENGTH + 1))

    errors = exc_info.value.errors()
    assert any(e["loc"] == ("full_name",) and e["type"] == "string_too_long" for e in errors)


def test_max_full_name_length_is_200():
    assert MAX_FULL_NAME_LENGTH == 200


@pytest.mark.parametrize(
    ("schema_cls", "base_payload"),
    [
        (SelfProfileUpdate, {}),
        (UserUpdate, {}),
        (UserCreate, {"email": "a@example.com", "password": "Password1!"}),
        (UserInvite, {"email": "a@example.com"}),
        (UserAdminCreate, {"email": "a@example.com", "password": "Password1!"}),
        (UserDetailsUpdate, {"email": "a@example.com"}),
    ],
)
def test_full_name_trims_and_rejects_blank(schema_cls, base_payload):
    trimmed = schema_cls(**base_payload, full_name="  Alice Example  ")
    assert trimmed.full_name == "Alice Example"

    assert schema_cls(**base_payload, full_name=None).full_name is None

    for blank in ("", "   ", "\t\n"):
        with pytest.raises(ValidationError) as exc_info:
            schema_cls(**base_payload, full_name=blank)
        errors = exc_info.value.errors()
        assert any(e["loc"] == ("full_name",) and e["type"] == "string_too_short" for e in errors)


def test_accept_invite_strips_before_length_and_allows_blank():
    padded = AcceptInviteRequest(token="tok", password="Password1!", full_name="  " + "a" * 200)
    assert padded.full_name == "a" * 200

    blank = AcceptInviteRequest(token="tok", password="Password1!", full_name=" " * 205)
    assert blank.full_name == ""
