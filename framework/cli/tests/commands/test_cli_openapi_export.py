"""``smpy openapi export`` writes an /api-only schema without a server (#456)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from simple_module_cli.cli import app
from simple_module_db.queries.stored_settings import Setting
from sqlalchemy import create_engine
from typer.testing import CliRunner


def test_export_writes_api_only_schema(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'x.db'}")
    monkeypatch.setenv("SM_API_TITLE", "Acme")
    out = tmp_path / "out" / "openapi.json"
    result = CliRunner().invoke(app, ["openapi", "export", "--out", str(out)])
    assert result.exit_code == 0, result.output
    schema = json.loads(out.read_text())
    assert schema["info"]["title"] == "Acme"
    assert schema["paths"]
    assert all(p.startswith("/api/") for p in schema["paths"])


def test_module_filter(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'x.db'}")
    out = tmp_path / "o.json"
    result = CliRunner().invoke(
        app, ["openapi", "export", "--out", str(out), "--module", "feature_flags"]
    )
    assert result.exit_code == 0, result.output
    ops = [o for i in json.loads(out.read_text())["paths"].values() for o in i.values()]
    assert ops and all(o["tags"][0] == "FeatureFlags" for o in ops)


@pytest.mark.parametrize("command", ["export", "gen-types"])
@pytest.mark.parametrize(
    ("state", "warning"),
    [
        ("empty", None),
        ("unmigrated", "host settings table is missing"),
        ("unreachable", "database connection failed"),
    ],
)
def test_openapi_host_settings_warning(
    tmp_path: Path, monkeypatch, command: str, state: str, warning: str | None
) -> None:
    db = tmp_path / "settings.db"
    url = f"sqlite+aiosqlite:///{db}"
    if state == "empty":
        engine = create_engine(f"sqlite:///{db}")
        Setting.__table__.create(engine)
        engine.dispose()
    elif state == "unreachable":
        url = "postgresql+asyncpg://nobody:nobody@127.0.0.1:1/nothing"

    (tmp_path / "templates").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SM_DATABASE_URL", url)
    monkeypatch.setenv("SM_ENVIRONMENT", "testing")
    monkeypatch.setenv("SM_SECRET_KEY", "k" * 64)
    monkeypatch.setattr(
        "simple_module_cli.tooling.openapi_types.tool_command",
        lambda _: (["openapi-typescript"], None),
    )

    result = CliRunner().invoke(app, ["openapi", command])

    assert result.exit_code == 0, result.output
    if warning is None:
        assert result.stderr == ""
    else:
        assert result.stderr.startswith("warning: ")
        assert warning in result.stderr


def test_export_app_factory_includes_host_routers_and_customize_offline(
    tmp_path: Path, monkeypatch
) -> None:
    """``smpy openapi export --app`` exports host routers + customize with no DB (#1181)."""
    (tmp_path / "templates").mkdir()
    (tmp_path / "custom_host.py").write_text(
        "\n".join(
            [
                "from fastapi import APIRouter",
                "from simple_module_hosting.boot.host import build_host_app",
                "",
                "extra_router = APIRouter(prefix='/api/custom', tags=['Custom'])",
                "",
                "@extra_router.get('/ping')",
                "async def ping() -> dict[str, bool]:",
                "    return {'ok': True}",
                "",
                "def _customize(app) -> None:",
                "    @app.get('/api/custom/customized')",
                "    async def customized() -> dict[str, str]:",
                "        return {'from': 'customize'}",
                "",
                "def create_app():",
                "    return build_host_app(",
                "        __file__,",
                "        app_name='OfflineApp',",
                "        routers=(extra_router,),",
                "        customize=_customize,",
                "    )",
                "",
                "app = create_app()",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    monkeypatch.setenv("SM_SECRET_KEY", "change-me-in-production")
    monkeypatch.setenv("SM_DATABASE_URL", "postgresql+asyncpg://nobody:nobody@127.0.0.1:1/nothing")

    out_factory = tmp_path / "from_factory.json"
    res = CliRunner().invoke(
        app, ["openapi", "export", "--app", "custom_host:create_app", "--out", str(out_factory)]
    )
    assert res.exit_code == 0, res.output
    schema = json.loads(out_factory.read_text())
    assert schema["info"]["title"] == "OfflineApp"
    assert "/api/custom/ping" in schema["paths"]
    assert "/api/custom/customized" in schema["paths"]

    out_instance = tmp_path / "from_instance.json"
    res2 = CliRunner().invoke(
        app, ["openapi", "export", "--app", "custom_host:app", "--out", str(out_instance)]
    )
    assert res2.exit_code == 0, res2.output
    assert json.loads(out_instance.read_text())["paths"].keys() == schema["paths"].keys()


def test_export_app_works_on_scaffolded_host_main(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "demo"
    created = CliRunner().invoke(
        app, ["new", "demo", "--yes", "--no-install", "--dest", str(target)]
    )
    assert created.exit_code == 0, created.output

    monkeypatch.chdir(target)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(target))
    monkeypatch.setenv("SM_DATABASE_URL", "postgresql+asyncpg://nobody:nobody@127.0.0.1:1/nothing")

    out = target / "cli" / "demo_cli" / "openapi.json"
    res = CliRunner().invoke(
        app, ["openapi", "export", "--app", "host.main:create_app", "--out", str(out)]
    )
    assert res.exit_code == 0, res.output
    schema = json.loads(out.read_text())
    assert schema["info"]["title"] == "demo"
    assert schema["paths"]


@pytest.mark.parametrize("bad_spec", ["no_colon", ":attr", "mod:", "no_such_module_xyz:create_app"])
def test_export_app_rejects_invalid_spec(tmp_path: Path, monkeypatch, bad_spec: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    res = CliRunner().invoke(app, ["openapi", "export", "--app", bad_spec])
    assert res.exit_code == 1
    assert "error:" in res.output.lower() or "error:" in (res.stderr or "").lower()


def test_export_app_filters_plain_fastapi_to_api_paths(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "plain_app.py").write_text(
        "\n".join(
            [
                "from fastapi import FastAPI",
                "def create_app() -> FastAPI:",
                "    app = FastAPI(title='Plain')",
                "    @app.get('/health')",
                "    async def health() -> dict[str, bool]:",
                "        return {'ok': True}",
                "    @app.get('/api/items')",
                "    async def items() -> list[str]:",
                "        return []",
                "    return app",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    out = tmp_path / "plain.json"
    res = CliRunner().invoke(
        app, ["openapi", "export", "--app", "plain_app:create_app", "--out", str(out)]
    )
    assert res.exit_code == 0, res.output
    paths = json.loads(out.read_text())["paths"]
    assert list(paths.keys()) == ["/api/items"]
