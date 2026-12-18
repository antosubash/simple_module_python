"""Tests for ``host/main.py`` default worker count by database backend (DX-14)."""

from __future__ import annotations

import os
import runpy
from pathlib import Path
from unittest.mock import patch

import pytest

_HOST_MAIN = Path(__file__).resolve().parents[1] / "main.py"


@pytest.mark.parametrize(
    ("development", "database_url", "override", "expected"),
    [
        (False, "sqlite+aiosqlite:///./app.db", None, "1"),
        (False, "sqlite+aiosqlite:///./app.db", "2", "2"),
        (False, "postgresql+asyncpg://localhost/app", None, "2"),
        (False, "postgresql+asyncpg://localhost/app", "1", "1"),
        (True, "sqlite+aiosqlite:///./app.db", None, None),
        (True, "postgresql+asyncpg://localhost/app", None, None),
    ],
)
def test_host_main_workers_default_by_database(
    development: bool, database_url: str, override: str | None, expected: str | None
) -> None:
    with (
        patch.dict(os.environ),
        patch("simple_module_hosting.boot.host.build_host_app") as build,
        patch("uvicorn.run") as run,
    ):
        os.environ.pop("WEB_CONCURRENCY", None)
        if override is not None:
            os.environ["WEB_CONCURRENCY"] = override
        build.return_value.state.sm.settings.is_development = development
        build.return_value.state.sm.settings.database_url = database_url
        runpy.run_path(str(_HOST_MAIN), run_name="__main__")
        assert run.call_args.kwargs["reload"] is development
        assert os.getenv("WEB_CONCURRENCY") == expected
