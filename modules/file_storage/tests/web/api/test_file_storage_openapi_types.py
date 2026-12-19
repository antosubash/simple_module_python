"""OpenAPI response-typing checks for file_storage binary/streaming routes (#1466)."""

from __future__ import annotations

from file_storage.core import constants
from file_storage.module import FileStorageModule
from simple_module_cli.tooling.openapi_types import filter_operations, untyped_operations
from simple_module_test import build_test_app


def test_file_storage_routes_declare_binary_and_redirect_openapi_responses() -> None:
    app = build_test_app(FileStorageModule, register_settings=False)
    schema = filter_operations(app.openapi(), ["file_storage"])
    assert untyped_operations(schema) == []

    auth_thumb = schema["paths"][f"{constants.ROUTE_PREFIX_API}{constants.PATH_FILE_THUMBNAIL}"][
        "get"
    ]["responses"]
    assert auth_thumb["200"]["content"][constants.THUMBNAIL_CONTENT_TYPE]["schema"] == {
        "type": "string",
        "format": "binary",
    }
    assert "304" not in auth_thumb

    public_thumb = schema["paths"][
        f"{constants.ROUTE_PREFIX_API}{constants.PATH_PUBLIC_THUMBNAIL}"
    ]["get"]["responses"]
    assert public_thumb["200"]["content"][constants.THUMBNAIL_CONTENT_TYPE]["schema"] == {
        "type": "string",
        "format": "binary",
    }
    assert "304" in public_thumb

    auth_download = schema["paths"][f"{constants.ROUTE_PREFIX_API}{constants.PATH_FILE_DOWNLOAD}"][
        "get"
    ]["responses"]
    assert auth_download["200"]["content"]["*/*"]["schema"] == {
        "type": "string",
        "format": "binary",
    }
    assert auth_download["206"]["content"]["*/*"]["schema"] == {
        "type": "string",
        "format": "binary",
    }
    assert {"302", "416"} <= set(auth_download)
    assert "304" not in auth_download

    for suffix in (constants.PATH_PUBLIC, constants.PATH_PUBLIC_NAMED):
        responses = schema["paths"][f"{constants.ROUTE_PREFIX_API}{suffix}"]["get"]["responses"]
        assert responses["200"]["content"]["*/*"]["schema"] == {
            "type": "string",
            "format": "binary",
        }
        assert responses["206"]["content"]["*/*"]["schema"] == {
            "type": "string",
            "format": "binary",
        }
        assert {"302", "304", "416"} <= set(responses)
