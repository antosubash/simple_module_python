"""Shared opt-in fixtures for worker principal, directory, and membership tests."""

from __future__ import annotations

import pytest
from background_tasks.worker import principals
from fastapi import FastAPI
from simple_module_hosting.config import _secret_key


@pytest.fixture
def isolate_principals(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_host_settings", "_app_registry", "_cached_registry", "_revision"):
        monkeypatch.setattr(principals, name, getattr(principals, name))


@pytest.fixture
def forbid_app_and_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_app(*_args, **_kwargs):
        raise AssertionError("FastAPI must not be instantiated by worker principal helpers")

    def fail_secret(*_args, **_kwargs):
        raise AssertionError("ensure_secret_key must not be called by worker principal helpers")

    monkeypatch.setattr(FastAPI, "__init__", fail_app)
    monkeypatch.setattr(_secret_key, "ensure_secret_key", fail_secret)
