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


@pytest.mark.parametrize("region", ["fips-us-east-1", "us-east-1-fips"])
def test_path_csp_allows_fips_region_aliases(region):
    from file_storage.core.settings import FileStorageSettings
    from file_storage.web.csp import s3_connect_origins

    settings = FileStorageSettings(
        backend="s3", s3_bucket="my-bucket", s3_region=region, s3_addressing_style="path"
    )
    assert "https://s3-fips.us-east-1.amazonaws.com" in s3_connect_origins(settings)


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
