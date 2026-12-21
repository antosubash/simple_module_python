"""``smpy new --with oidc|keycloak`` yields a host whose auth provider is that module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from simple_module_cli.cli import app
from simple_module_cli.sources.catalog import preset_modules
from typer.testing import CliRunner


def _new(tmp_path: Path, *args: str):
    target = tmp_path / "demo"
    result = CliRunner().invoke(
        app, ["new", "demo", "--yes", "--no-install", "--dest", str(target), *args]
    )
    assert result.exit_code == 0, result.output
    return target, result.output


@pytest.mark.parametrize("provider", ["oidc", "keycloak"])
def test_external_provider_replaces_the_presets_users(tmp_path: Path, provider: str) -> None:
    target, output = _new(tmp_path, "--preset", "minimal", "--with", provider)
    pyproject = (target / "host" / "pyproject.toml").read_text()
    assert f"simple_module_{provider}" in pyproject
    assert "simple_module_users" not in pyproject
    assert "Left out users" in output
    assert f"Modules: auth, {provider}" in output


def test_standard_preset_keeps_dashboard_and_permissions(tmp_path: Path) -> None:
    target, _ = _new(tmp_path, "--with", "oidc")
    pyproject = (target / "host" / "pyproject.toml").read_text()
    assert "simple_module_dashboard" in pyproject
    assert "simple_module_permissions" in pyproject
    assert "simple_module_users" not in pyproject


def test_naming_users_explicitly_keeps_both_providers(tmp_path: Path) -> None:
    target, output = _new(tmp_path, "--preset", "minimal", "--with", "users,oidc")
    pyproject = (target / "host" / "pyproject.toml").read_text()
    assert "simple_module_users" in pyproject
    assert "simple_module_oidc" in pyproject
    assert "Left out" not in output


def test_users_stay_without_an_external_provider(tmp_path: Path) -> None:
    modules, dropped = preset_modules("minimal", ["mail"])
    assert modules == ["users", "mail"]
    assert dropped == []


def test_landing_route_passes_the_providers_login_url(tmp_path: Path) -> None:
    target, _ = _new(tmp_path, "--preset", "minimal", "--with", "oidc")
    routes = (target / "host" / "routes.py").read_text()
    assert "get_auth_provider" in routes and '"loginUrl"' in routes
    assert json.dumps("/users/login") not in routes


def test_landing_hides_developer_copy_outside_development(tmp_path: Path) -> None:
    target, _ = _new(tmp_path, "--preset", "minimal")
    page = (target / "host" / "client_app" / "pages" / "Landing.tsx").read_text()
    routes = (target / "host" / "routes.py").read_text()
    assert '"isDevelopment"' in routes and '== "development"' in routes
    # The next-steps card, the docs link and the "edit this file" copy sit behind the flag.
    assert page.count("isDevelopment &&") == 2 and "isDevelopment ? (" in page
    assert page.index("Next steps") > page.index("{isDevelopment && (")
