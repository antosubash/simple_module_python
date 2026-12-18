"""OpenAPI response-typing checks for branding binary asset routes (#1466)."""

from __future__ import annotations

from branding.module import BrandingModule
from simple_module_cli.tooling.openapi_types import filter_operations, untyped_operations
from simple_module_test import build_test_app


def test_branding_routes_have_no_untyped_openapi_responses() -> None:
    app = build_test_app(BrandingModule, register_settings=False)
    schema = filter_operations(app.openapi(), ["branding"])
    assert untyped_operations(schema) == []
