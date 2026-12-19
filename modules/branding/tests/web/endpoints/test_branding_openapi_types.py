"""OpenAPI response-typing checks for branding binary asset routes (#1466)."""

from __future__ import annotations

from branding.core import constants
from branding.module import BrandingModule
from simple_module_cli.tooling.openapi_types import filter_operations, untyped_operations
from simple_module_test import build_test_app


def test_branding_routes_declare_binary_and_redirect_openapi_responses() -> None:
    app = build_test_app(BrandingModule, register_settings=False)
    schema = filter_operations(app.openapi(), ["branding"])
    assert untyped_operations(schema) == []

    for suffix in (constants.PATH_LOGO, constants.PATH_LOGO_DARK, constants.PATH_FAVICON):
        path = f"{constants.ROUTE_PREFIX}{suffix}"
        op = schema["paths"][path]["get"]
        responses = op["responses"]
        assert responses["200"]["content"]["image/*"]["schema"] == {
            "type": "string",
            "format": "binary",
        }
        assert "302" in responses
