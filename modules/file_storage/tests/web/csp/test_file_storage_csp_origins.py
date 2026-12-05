"""S3 CSP origins stay offline and follow the running backend (#1366, #1375)."""

import pytest


@pytest.mark.parametrize(
    ("initial", "changes", "before", "after"),
    [
        (
            {"s3_public_endpoint_url": "https://old.example.test"},
            {"s3_public_endpoint_url": "https://new.example.test"},
            ["https://old.example.test"],
            ["https://new.example.test"],
        ),
        (
            {},
            {"s3_endpoint_url": "https://new.example.test"},
            ["https://s3.example.test"],
            ["https://new.example.test"],
        ),
        (
            {},
            {"backend": "filesystem"},
            ["https://s3.example.test"],
            [],
        ),
        (
            {},
            {"s3_addressing_style": "virtual"},
            ["https://s3.example.test"],
            ["https://s3.example.test", "https://old-bucket.s3.example.test"],
        ),
        (
            {"s3_addressing_style": "virtual"},
            {"s3_bucket": "new-bucket"},
            ["https://s3.example.test", "https://old-bucket.s3.example.test"],
            ["https://s3.example.test", "https://new-bucket.s3.example.test"],
        ),
        (
            {"s3_endpoint_url": "", "s3_addressing_style": "virtual"},
            {"s3_region": "eu-west-1"},
            [
                "https://old-bucket.s3.us-east-1.amazonaws.com",
                "https://old-bucket.s3.amazonaws.com",
            ],
            [
                "https://old-bucket.s3.eu-west-1.amazonaws.com",
                "https://old-bucket.s3.amazonaws.com",
            ],
        ),
    ],
    ids=["public-endpoint", "endpoint", "backend", "path-to-virtual", "bucket", "region"],
)
def test_csp_follows_running_s3_backend_until_restart(initial, changes, before, after):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from file_storage.backends import build_backend
    from file_storage.core.settings import FileStorageSettings
    from file_storage.web.csp import connect_src_provider

    settings = FileStorageSettings(
        backend="s3",
        s3_bucket="old-bucket",
        s3_region="us-east-1",
        s3_endpoint_url="https://s3.example.test",
        s3_addressing_style="path",
    ).model_copy(update=initial)
    services = SimpleNamespace(settings=settings, backend=build_backend(settings))
    app = FastAPI()
    app.state.file_storage = services
    expected_before = [("connect-src", origin) for origin in before]
    assert connect_src_provider(app) == expected_before

    # Mutating the saved object must not change the running backend's origins.
    for name, value in changes.items():
        setattr(services.settings, name, value)
    assert connect_src_provider(app) == expected_before

    services.backend = build_backend(services.settings)
    assert connect_src_provider(app) == [("connect-src", origin) for origin in after]


def test_filesystem_csp_ignores_saved_s3_settings(tmp_path):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from file_storage.backends import build_backend
    from file_storage.core.settings import FileStorageSettings
    from file_storage.web.csp import connect_src_provider

    app = FastAPI()
    assert connect_src_provider(app) == []
    backend = build_backend(FileStorageSettings(fs_root_path=str(tmp_path)))
    app.state.file_storage = SimpleNamespace(
        backend=backend,
        settings=FileStorageSettings(backend="s3", s3_bucket="bucket", s3_region="us-east-1"),
    )
    assert connect_src_provider(app) == []


@pytest.mark.parametrize("region", ["", "bad region", "bad/region"])
def test_path_csp_omits_invalid_regions_and_caches_the_failure(region):
    from file_storage.core.settings import FileStorageSettings
    from file_storage.web.csp import _aws_path_style_origin, s3_connect_origins

    pytest.importorskip("botocore")
    settings = FileStorageSettings(
        backend="s3", s3_bucket="my-bucket", s3_region="us-east-1", s3_addressing_style="path"
    ).model_copy(update={"s3_region": region})
    _aws_path_style_origin.cache_clear()
    try:
        assert s3_connect_origins(settings) == []
        assert s3_connect_origins(settings) == []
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
