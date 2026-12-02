"""OpenAPI response-typing checks for built-in users auth routes (#1348)."""

from __future__ import annotations

from simple_module_cli.tooling.openapi_types import filter_operations, untyped_operations


def test_users_routes_have_no_untyped_openapi_responses(users_app):
    """Every built-in users /api route has a typed OpenAPI response (no smpy gen warnings)."""
    users_schema = filter_operations(users_app.openapi(), ["users"])
    assert untyped_operations(users_schema) == []

    paths = users_schema["paths"]
    assert (
        paths["/api/users/auth/token"]["delete"]["responses"]["200"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        == "#/components/schemas/TokenRevokeResponse"
    )
    for path, code in (
        ("/api/users/auth/forgot-password", "202"),
        ("/api/users/auth/reset-password", "200"),
        ("/api/users/auth/request-verify-token", "202"),
    ):
        assert paths[path]["post"]["responses"][code]["content"]["application/json"]["schema"] == {
            "type": "null"
        }

    login_responses = paths["/api/users/auth/{provider}/login"]["get"]["responses"]
    assert "302" in login_responses
    assert "303" in login_responses
    assert "200" not in login_responses

    callback_responses = paths["/api/users/auth/{provider}/callback"]["get"]["responses"]
    assert "303" in callback_responses
    assert "302" not in callback_responses
    assert "200" not in callback_responses
