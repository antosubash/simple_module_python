"""Path-style AWS CSP origins come from an offline botocore presign (#1366)."""

import pytest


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
