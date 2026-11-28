"""Tests for scaffolding the project CLI (`smpy new` / `--no-cli` / `smpy add cli`, #1181)."""

from __future__ import annotations

import importlib.util
import json
import tomllib
from pathlib import Path

from simple_module_cli.cli import app
from typer.testing import CliRunner


def test_sm_new_scaffolds_cli_and_api_tokens_by_default(tmp_path: Path) -> None:
    target = tmp_path / "my-app"
    result = CliRunner().invoke(
        app, ["new", "my-app", "--yes", "--no-install", "--dest", str(target)]
    )
    assert result.exit_code == 0, result.output

    # cli/ is a sibling workspace member, not nested inside host/.
    assert not (target / "host" / "cli").exists()
    cli_dir = target / "cli"
    cli_py = tomllib.loads((cli_dir / "pyproject.toml").read_text())
    assert cli_py["project"]["name"] == "my-app-cli"
    assert cli_py["project"]["scripts"] == {"my-app": "my_app_cli:main"}
    assert any(d.startswith("simple_module_remote==") for d in cli_py["project"]["dependencies"])
    assert cli_py["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["my_app_cli"]

    assert (cli_dir / "my_app_cli" / "__init__.py").is_file()
    assert (cli_dir / "my_app_cli" / "defaults.toml").is_file()
    schema = json.loads((cli_dir / "my_app_cli" / "openapi.json").read_text())
    assert schema["openapi"] == "3.1.0"
    assert (cli_dir / "README.md").is_file()

    # api_tokens is wired into the host automatically.
    host_py = (target / "host" / "pyproject.toml").read_text()
    assert "simple_module_api_tokens==" in host_py

    # Makefile and CI/release workflows are wired.
    makefile = (target / "Makefile").read_text()
    assert "cli-schema:" in makefile
    assert "ci-cli-schema-fresh:" in makefile
    assert "--app host.main:create_app" in makefile
    assert "CLI_SCHEMA = cli/my_app_cli/openapi.json" in makefile

    ci_yml = (target / ".github" / "workflows" / "cli.yml").read_text()
    assert "make ci-cli-schema-fresh" in ci_yml
    rel_yml = (target / ".github" / "workflows" / "release-cli.yml").read_text()
    assert "make ci-cli-schema-fresh" in rel_yml
    assert "uv build cli --wheel --out-dir cli/dist" in rel_yml

    # Docker workspace build copies cli/pyproject.toml before `uv sync --all-packages`.
    dockerfile = (target / "docker" / "host.Dockerfile").read_text()
    assert "COPY cli/pyproject.toml cli/" in dockerfile
    assert dockerfile.index("COPY cli/pyproject.toml cli/") < dockerfile.index(
        "uv sync --all-packages --no-dev --no-install-workspace"
    )

    # The generated CLI entrypoint actually builds a runnable CLI via simple_module_remote.
    spec = importlib.util.spec_from_file_location(
        "my_app_cli_test_mod", cli_dir / "my_app_cli" / "__init__.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cli_group = mod.make_cli()
    assert cli_group.name == "my-app"


def test_sm_new_no_cli_skips_cli_and_api_tokens(tmp_path: Path) -> None:
    target = tmp_path / "my-app"
    result = CliRunner().invoke(
        app, ["new", "my-app", "--yes", "--no-cli", "--no-install", "--dest", str(target)]
    )
    assert result.exit_code == 0, result.output
    assert not (target / "cli").exists()
    assert not (target / ".github" / "workflows" / "cli.yml").exists()
    assert not (target / ".github" / "workflows" / "release-cli.yml").exists()
    ws = tomllib.loads((target / "pyproject.toml").read_text())
    assert ws["tool"]["uv"]["workspace"]["members"] == ["host", "modules/*"]
    assert "simple_module_api_tokens" not in (target / "host" / "pyproject.toml").read_text()
    assert "cli-schema:" not in (target / "Makefile").read_text()
    assert "COPY cli/pyproject.toml cli/" not in (target / "docker" / "host.Dockerfile").read_text()


def test_sm_new_with_api_tokens_and_no_cli_uses_catalog(tmp_path: Path) -> None:
    target = tmp_path / "my-app"
    result = CliRunner().invoke(
        app,
        [
            "new",
            "my-app",
            "--yes",
            "--no-cli",
            "--preset",
            "minimal",
            "--with",
            "api_tokens",
            "--no-install",
            "--dest",
            str(target),
        ],
    )
    assert result.exit_code == 0, result.output
    host_py = (target / "host" / "pyproject.toml").read_text()
    assert "simple_module_api_tokens==" in host_py
    assert "simple_module_auth==" in host_py


def test_sm_new_cli_name_override(tmp_path: Path) -> None:
    target = tmp_path / "my-app"
    result = CliRunner().invoke(
        app,
        ["new", "my-app", "--yes", "--cli-name", "acme", "--no-install", "--dest", str(target)],
    )
    assert result.exit_code == 0, result.output
    cli_py = tomllib.loads((target / "cli" / "pyproject.toml").read_text())
    assert cli_py["project"]["name"] == "acme-cli"
    assert cli_py["project"]["scripts"] == {"acme": "acme_cli:main"}
    assert (target / "cli" / "acme_cli" / "__init__.py").is_file()
    assert "CLI_SCHEMA = cli/acme_cli/openapi.json" in (target / "Makefile").read_text()


def test_sm_new_flat_scaffolds_standalone_cli(tmp_path: Path) -> None:
    target = tmp_path / "flat-app"
    result = CliRunner().invoke(
        app, ["new", "flat-app", "--yes", "--flat", "--no-install", "--dest", str(target)]
    )
    assert result.exit_code == 0, result.output
    assert (target / "cli" / "flat_app_cli" / "__init__.py").is_file()
    assert "[tool.uv.workspace]" not in (target / "pyproject.toml").read_text()
    assert "--app main:create_app" in (target / "Makefile").read_text()
    assert "uv run --project cli flat-app --help" in result.output
    assert "uv run --project cli flat-app --help" in (target / "cli" / "README.md").read_text()


def test_sm_add_cli_is_idempotent_and_never_overwrites_edits(tmp_path: Path) -> None:
    runner = CliRunner()
    target = tmp_path / "legacy-app"
    init = runner.invoke(
        app, ["new", "legacy-app", "--yes", "--no-cli", "--no-install", "--dest", str(target)]
    )
    assert init.exit_code == 0, init.output

    # First `smpy add cli` scaffolds everything and reports missing api_tokens steps.
    first = runner.invoke(app, ["add", "cli", "--path", str(target), "--no-sync"])
    assert first.exit_code == 0, first.output
    assert "simple_module_api_tokens" in first.output
    assert "SM_MODULES_ENABLED" in first.output
    assert 'smpy migrations new api_tokens -m "add api_tokens"' in first.output

    ws = tomllib.loads((target / "pyproject.toml").read_text())
    assert "cli" in ws["tool"]["uv"]["workspace"]["members"]
    assert "legacy-app-cli" in ws["project"]["dependencies"]

    # User edits generated files.
    defaults_path = target / "cli" / "legacy_app_cli" / "defaults.toml"
    readme_path = target / "cli" / "README.md"
    ci_path = target / ".github" / "workflows" / "cli.yml"
    defaults_custom = '[env.staging]\nurl = "https://staging.example.com"\n'
    readme_custom = "# Custom CLI docs\n"
    ci_custom = "# Custom workflow\n"
    defaults_path.write_text(defaults_custom, encoding="utf-8")
    readme_path.write_text(readme_custom, encoding="utf-8")
    ci_path.write_text(ci_custom, encoding="utf-8")
    makefile_before = (target / "Makefile").read_text()

    # Second `smpy add cli` is a clean no-op and preserves every edited file.
    second = runner.invoke(app, ["add", "cli", "--path", str(target), "--no-sync"])
    assert second.exit_code == 0, second.output
    assert "no files overwritten" in second.output.lower()
    assert defaults_path.read_text() == defaults_custom
    assert readme_path.read_text() == readme_custom
    assert ci_path.read_text() == ci_custom
    assert (target / "Makefile").read_text() == makefile_before
    ws_after = tomllib.loads((target / "pyproject.toml").read_text())
    assert ws_after["tool"]["uv"]["workspace"]["members"].count("cli") == 1


def test_sm_add_cli_skips_api_tokens_note_when_present_and_keeps_custom_name(
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    target = tmp_path / "demo"
    init = runner.invoke(
        app,
        ["new", "demo", "--yes", "--cli-name", "acme", "--no-install", "--dest", str(target)],
    )
    assert init.exit_code == 0, init.output

    rerun = runner.invoke(app, ["add", "cli", "--path", str(target), "--no-sync"])
    assert rerun.exit_code == 0, rerun.output
    assert "simple_module_api_tokens is not declared" not in rerun.output
    # Did not create a duplicate cli/demo_cli package alongside cli/acme_cli.
    assert not (target / "cli" / "demo_cli").exists()
    assert (target / "cli" / "acme_cli" / "__init__.py").is_file()


def test_sm_add_cli_errors_without_pyproject(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["add", "cli", "--path", str(tmp_path)])
    assert result.exit_code != 0
    assert "pyproject.toml" in result.output.lower()


def test_sm_add_cli_rejects_conflicting_cli_name_without_mutating_tree(tmp_path: Path) -> None:
    runner = CliRunner()
    target = tmp_path / "demo"
    assert (
        runner.invoke(
            app,
            ["new", "demo", "--yes", "--cli-name", "acme", "--no-install", "--dest", str(target)],
        ).exit_code
        == 0
    )
    root_before = (target / "pyproject.toml").read_text()

    conflict = runner.invoke(
        app, ["add", "cli", "--path", str(target), "--cli-name", "other", "--no-sync"]
    )
    assert conflict.exit_code != 0
    assert "already defines" in conflict.output.lower()
    assert not (target / "cli" / "other_cli").exists()
    assert (target / "pyproject.toml").read_text() == root_before


def test_reserved_cli_name_smpy_is_rejected(tmp_path: Path) -> None:
    runner = CliRunner()
    res1 = runner.invoke(
        app,
        [
            "new",
            "demo",
            "--yes",
            "--cli-name",
            "smpy",
            "--no-install",
            "--dest",
            str(tmp_path / "a"),
        ],
    )
    assert res1.exit_code != 0
    assert "reserved" in res1.output.lower()
    assert not (tmp_path / "a").exists()

    res2 = runner.invoke(
        app,
        ["new", "smpy", "--yes", "--no-install", "--dest", str(tmp_path / "b")],
    )
    assert res2.exit_code != 0
    assert "reserved" in res2.output.lower()
    assert not (tmp_path / "b").exists()


def test_sm_add_cli_supports_pre_1181_app_entrypoint(tmp_path: Path) -> None:
    runner = CliRunner()
    for flat in (False, True):
        target = tmp_path / ("flat" if flat else "ws")
        args = ["new", "legacy", "--yes", "--no-cli", "--no-install", "--dest", str(target)]
        if flat:
            args.append("--flat")
        assert runner.invoke(app, args).exit_code == 0

        # Simulate a pre-#1181 host/main.py (or main.py) with only `app = build_host_app(...)`.
        main_py = (target if flat else target / "host") / "main.py"
        main_py.write_text(
            "from simple_module_hosting.boot.host import build_host_app\n"
            'app = build_host_app(__file__, app_name="legacy", routers=("routes:router",))\n',
            encoding="utf-8",
        )
        res = runner.invoke(app, ["add", "cli", "--path", str(target), "--no-sync"])
        assert res.exit_code == 0, res.output
        expected_target = "--app main:app" if flat else "--app host.main:app"
        assert expected_target in (target / "Makefile").read_text()
        if not flat:
            assert (
                "COPY cli/pyproject.toml cli/"
                in (target / "docker" / "host.Dockerfile").read_text()
            )
