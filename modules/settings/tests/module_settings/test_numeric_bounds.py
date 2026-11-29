"""Numeric bounds extraction and DB pool upper bounds (#1283)."""

from __future__ import annotations

import math

import pytest
from background_tasks.core.db_settings import WorkerDatabaseSettings
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings
from settings.module_settings._field_meta import numeric_bounds_for
from settings.module_settings.discovery import _build_view
from settings.module_settings.props import serialize
from simple_module_hosting.config.settings import Settings


class _BoundedSettings(BaseSettings):
    inclusive: int = Field(default=5, ge=1, le=100)
    exclusive: float = Field(default=0.5, gt=0.0, lt=1.0)
    non_finite: float = Field(default=1.0, ge=-math.inf, le=math.inf)
    huge_int: int = Field(default=1, le=2**2048)
    unbounded: int = 10


def test_numeric_bounds_extracted_and_serialized():
    inclusive_bounds = numeric_bounds_for(_BoundedSettings.model_fields["inclusive"])
    assert inclusive_bounds == {"min": 1, "max": 100}

    exclusive_bounds = numeric_bounds_for(_BoundedSettings.model_fields["exclusive"])
    assert exclusive_bounds == {"exclusive_min": 0.0, "exclusive_max": 1.0}

    assert numeric_bounds_for(_BoundedSettings.model_fields["non_finite"]) == {}
    assert numeric_bounds_for(_BoundedSettings.model_fields["huge_int"]) == {}
    assert numeric_bounds_for(_BoundedSettings.model_fields["unbounded"]) == {}

    view = _build_view("Bounded", "bounded", _BoundedSettings())
    props = serialize([view])[0]["fields"]
    by_name = {f["name"]: f for f in props}
    assert by_name["inclusive"]["min"] == 1
    assert by_name["inclusive"]["max"] == 100
    assert by_name["exclusive"]["exclusive_min"] == 0.0
    assert by_name["exclusive"]["exclusive_max"] == 1.0
    assert by_name["non_finite"]["min"] is None
    assert by_name["non_finite"]["max"] is None
    assert by_name["unbounded"]["min"] is None
    assert by_name["unbounded"]["max"] is None


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [
        ("db_pool_size", 0),
        ("db_pool_size", 999_999),
        ("db_max_overflow", -1),
        ("db_max_overflow", 999_999),
        ("db_recycle", -1),
        ("db_recycle", 2_147_483_648),
        ("db_statement_timeout_ms", -1),
        ("db_statement_timeout_ms", 2_147_483_648),
    ],
)
def test_worker_database_settings_reject_out_of_range_values(field_name: str, bad_value: int):
    with pytest.raises(ValidationError):
        WorkerDatabaseSettings(**{field_name: bad_value})


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [
        ("db_pool_size", -1),
        ("db_pool_size", 999_999),
        ("db_max_overflow", -2),
        ("db_max_overflow", 999_999),
        ("db_pool_recycle", -2),
        ("db_pool_recycle", 2_147_483_648),
        ("db_statement_timeout_ms", 2_147_483_648),
    ],
)
def test_host_database_settings_reject_out_of_range_values(field_name: str, bad_value: int):
    with pytest.raises(ValidationError):
        Settings(**{field_name: bad_value})


def test_host_database_settings_preserve_sqlalchemy_sentinels():
    s = Settings(
        db_pool_size=0,
        db_max_overflow=-1,
        db_pool_recycle=-1,
        db_statement_timeout_ms=7_200_000,
    )
    assert s.db_pool_size == 0
    assert s.db_max_overflow == -1
    assert s.db_pool_recycle == -1
    assert s.db_statement_timeout_ms == 7_200_000
