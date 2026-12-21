"""Compose worker/beat services of a scaffold: healthchecks and the database URL."""

from __future__ import annotations

from pathlib import Path

import pytest
from simple_module_cli.scaffold.app_project import create_app_project


def _create(target: Path, selected: list[str], *, db: str = "sqlite") -> None:
    create_app_project(target, name="demo-app", db=db, tenancy=False, selected=selected, flat=False)


@pytest.mark.parametrize("db", ["sqlite", pytest.param("postgres", id="pg")])
def test_worker_and_beat_do_not_inherit_the_web_healthcheck(tmp_path: Path, db: str) -> None:
    # The app image HEALTHCHECK curls :8000; worker and beat serve no HTTP, so
    # an orchestrator that acts on health would restart them forever.
    yaml = pytest.importorskip("yaml")
    target = tmp_path / "demo"
    _create(target, ["users", "background_tasks"], db=db)
    services = yaml.safe_load((target / "docker-compose.yml").read_text())["services"]
    assert "inspect ping" in services["worker"]["healthcheck"]["test"][-1]
    assert services["beat"]["healthcheck"] == {"disable": True}
    assert "healthcheck" not in services["app"]


def test_sqlite_compose_reads_the_database_url_from_env_with_a_default(tmp_path: Path) -> None:
    yaml = pytest.importorskip("yaml")
    target = tmp_path / "demo"
    _create(target, ["users", "background_tasks"])
    services = yaml.safe_load((target / "docker-compose.yml").read_text())["services"]
    expected = "${SM_COMPOSE_DATABASE_URL:-sqlite+aiosqlite:////app/data/app.db}"
    for name in ("app", "worker", "beat"):
        assert services[name]["environment"]["SM_DATABASE_URL"] == expected
