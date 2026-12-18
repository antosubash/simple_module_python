"""OpenAPI response-typing checks for file_storage binary/streaming routes (#1466)."""

from __future__ import annotations

from file_storage.module import FileStorageModule
from simple_module_cli.tooling.openapi_types import filter_operations, untyped_operations
from simple_module_test import build_test_app


def test_file_storage_routes_have_no_untyped_openapi_responses() -> None:
    app = build_test_app(FileStorageModule, register_settings=False)
    schema = filter_operations(app.openapi(), ["file_storage"])
    assert untyped_operations(schema) == []
