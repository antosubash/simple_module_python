"""Unit tests for session_logout_event."""

import warnings
from typing import Any
from uuid import UUID

import pytest
from auth.contracts.events import session_logout_event
from auth.contracts.schemas import UserContext
from auth.contracts.tokens import AUTH_KIND_BEARER
from starlette.requests import Request


@pytest.mark.parametrize("local_account", [False, True], ids=["external", "local"])
def test_validated_session_user_returns_event_without_warning(local_account):
    user = UserContext(
        id="74fefc26-66cb-4914-a51f-c88f27e66bb3", email="session@example.com", name="Session"
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        event = session_logout_event(user=user, local_account=local_account)

    assert event is not None
    assert event.user_id == (
        UUID("74fefc26-66cb-4914-a51f-c88f27e66bb3")
        if local_account
        else "74fefc26-66cb-4914-a51f-c88f27e66bb3"
    )
    assert event.email == "session@example.com"
    assert not caught


def test_external_subject_preserves_case_sensitive_string():
    user = UserContext(id="ExternalSubject", email="session@example.com", name="Session")
    event = session_logout_event(user, local_account=False)
    assert event is not None
    assert event.user_id == "ExternalSubject"
    assert event.email == "session@example.com"


def test_none_omitted_and_bearer_users_return_none():
    bearer = UserContext(
        id="bearer", email="bearer@example.com", name="Bearer", auth_kind=AUTH_KIND_BEARER
    )
    assert session_logout_event(local_account=True) is None
    assert session_logout_event(None, local_account=True) is None
    assert session_logout_event(bearer, local_account=False) is None


def test_removed_request_calling_conventions_are_rejected():
    fn: Any = session_logout_event
    request = Request({"type": "http"})
    request.state.user = UserContext(
        id="74fefc26-66cb-4914-a51f-c88f27e66bb3", email="session@example.com", name="Session"
    )
    with pytest.raises(TypeError, match="request"):
        fn(request=request, local_account=False)
    with pytest.raises(AttributeError):
        fn(request, local_account=False)
