"""Storage location changes require coordinated restarts (#691)."""

import pytest


@pytest.mark.parametrize(
    "name",
    [
        "backend",
        "fs_root_path",
        "s3_bucket",
        "s3_region",
        "s3_access_key_id",
        "s3_secret_access_key",
        "s3_endpoint_url",
        "s3_public_endpoint_url",
        "s3_signature_version",
        "s3_addressing_style",
    ],
)
def test_backend_construction_fields_advertise_restart(name):
    from file_storage.core.settings import FileStorageSettings
    from settings.module_settings.discovery import _field_view

    field = _field_view(name, FileStorageSettings(), "SM_FILE_STORAGE_")
    assert field.requires_restart is True


@pytest.mark.parametrize("value", ["host", "", "PATH", "path ", None])
def test_unknown_addressing_style_is_rejected_at_config_time(value) -> None:
    from file_storage.core.settings import FileStorageSettings
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        FileStorageSettings(s3_addressing_style=value)


def test_addressing_style_exposes_choices_and_import_env_name():
    from file_storage.core.settings import FileStorageSettings
    from settings.core.env_vars import env_prefix_for
    from settings.module_settings.discovery import _field_view

    field = _field_view(
        "s3_addressing_style", FileStorageSettings(), env_prefix_for("file_storage")
    )
    assert field.choices == ["auto", "path", "virtual"]
    assert field.env_var == "SM_FILE_STORAGE_S3_ADDRESSING_STYLE"


@pytest.mark.parametrize("region", ["", "bad region", "bad/region"])
def test_path_csp_omits_invalid_regions_and_caches_the_failure(region):
    from types import SimpleNamespace

    from file_storage.core.settings import FileStorageSettings
    from file_storage.web.csp import _aws_path_style_origin, connect_src_provider

    pytest.importorskip("botocore")
    settings = FileStorageSettings(
        backend="s3", s3_bucket="my-bucket", s3_region="us-east-1", s3_addressing_style="path"
    ).model_copy(update={"s3_region": region})
    app = SimpleNamespace(state=SimpleNamespace(file_storage=SimpleNamespace(settings=settings)))
    _aws_path_style_origin.cache_clear()
    try:
        assert connect_src_provider(app) == []
        assert connect_src_provider(app) == []
        assert _aws_path_style_origin.cache_info().misses == 1
        assert _aws_path_style_origin.cache_info().hits == 1
    finally:
        _aws_path_style_origin.cache_clear()


@pytest.mark.parametrize(
    ("region", "regional_origin"),
    [
        ("eu-west-1", "https://s3.eu-west-1.amazonaws.com"),
        ("us-east-1", "https://s3.us-east-1.amazonaws.com"),
        ("cn-north-1", "https://s3.cn-north-1.amazonaws.com.cn"),
        ("us-iso-east-1", "https://s3.us-iso-east-1.c2s.ic.gov"),
        ("not-a-region", "https://s3.not-a-region.amazonaws.com"),
        ("fips-us-east-1", "https://s3-fips.us-east-1.amazonaws.com"),
        ("us-east-1-fips", "https://s3-fips.us-east-1.amazonaws.com"),
    ],
)
def test_path_csp_stays_offline_with_auto_sdk_defaults(monkeypatch, region, regional_origin):
    from unittest.mock import patch

    from file_storage.core.settings import FileStorageSettings
    from file_storage.web.csp import _aws_path_style_origin, s3_connect_origins

    pytest.importorskip("botocore")
    monkeypatch.setenv("AWS_CONFIG_FILE", "/dev/null")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/dev/null")
    monkeypatch.setenv("AWS_DEFAULTS_MODE", "auto")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "false")
    monkeypatch.delenv("AWS_EXECUTION_ENV", raising=False)
    settings = FileStorageSettings(
        backend="s3", s3_bucket="my-bucket", s3_region=region, s3_addressing_style="path"
    )
    _aws_path_style_origin.cache_clear()
    try:
        with patch(
            "botocore.httpsession.URLLib3Session.send", side_effect=AssertionError("network I/O")
        ) as send:
            assert s3_connect_origins(settings) == [
                regional_origin,
                "https://s3.amazonaws.com",
            ]
            send.assert_not_called()
    finally:
        _aws_path_style_origin.cache_clear()


async def test_health_check_reads_current_backend(tmp_path):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from file_storage.backends.filesystem import FilesystemBackend
    from file_storage.core.health import build_backend_check
    from simple_module_core.web.health import HealthStatus

    app = FastAPI()
    app.state.file_storage = SimpleNamespace(backend=None)
    check = build_backend_check(app)
    assert (await check()).status == HealthStatus.UNHEALTHY
    app.state.file_storage.backend = FilesystemBackend(root=tmp_path)
    assert (await check()).status == HealthStatus.HEALTHY


async def test_root_change_applies_after_backend_restart(
    authenticated_client, storage, tmp_path, checksum_calls
):
    from file_storage.backends import build_backend
    from file_storage.backends.filesystem import FilesystemBackend

    old_root = tmp_path / "old"
    new_root = tmp_path / "new"
    storage.settings.fs_root_path = str(old_root)
    storage.backend = FilesystemBackend(root=old_root)
    original_backend = storage.backend
    response = await authenticated_client.put(
        "/api/settings/modules/file_storage", json={"fs_root_path": str(new_root)}
    )
    assert response.status_code == 200, response.text
    assert storage.backend is original_backend
    response = await authenticated_client.post(
        "/api/file-storage/upload", files={"file": ("before.txt", b"before restart", "text/plain")}
    )
    assert response.status_code == 201, response.text
    assert [p.read_bytes() for p in old_root.rglob("*.txt")] == [b"before restart"]
    assert not new_root.exists()

    # Simulate startup constructing the backend from the newly hydrated settings.
    storage.backend = build_backend(storage.settings)
    response = await authenticated_client.post(
        "/api/file-storage/upload", files={"file": ("after.txt", b"after restart", "text/plain")}
    )
    assert response.status_code == 201, response.text
    assert [p.read_bytes() for p in new_root.rglob("*.txt")] == [b"after restart"]
