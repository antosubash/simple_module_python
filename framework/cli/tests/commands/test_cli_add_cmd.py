"""Tests for `smpy add` — end-to-end against local git fixture repos."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import typer
from simple_module_cli.commands.add_cmd import _unknown_ref_message, run_add
from simple_module_cli.sources.git_source import RefNotFoundError

HOST = (
    '[project]\nname = "myhost"\nversion = "0.1.0"\n'
    'dependencies = ["simple_module_core>=0.1,<1.0"]\n'
)


@pytest.fixture
def host_pyproject(tmp_path: Path) -> Path:
    p = tmp_path / "host" / "pyproject.toml"
    p.parent.mkdir()
    p.write_text(HOST, encoding="utf-8")
    return p


def _recorder():
    calls: list[list[str]] = []

    def runner(cmd: list[str], cwd: Path) -> int:
        calls.append(cmd)
        return 0

    return calls, runner


def test_add_single_module_from_git(make_git_module_repo, host_pyproject) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.2.0", None, True)], tags=["v0.2.0"])
    calls, runner = _recorder()
    added = run_add(
        f"git+{repo.as_uri()}@v0.2.0",
        pyproject=host_pyproject,
        exec_runner=runner,
    )
    assert added == ["simple_module_blog"]
    text = host_pyproject.read_text(encoding="utf-8")
    assert "simple_module_blog>=0.2.0,<1.0" in text
    assert 'tag = "v0.2.0"' in text
    assert ["uv", "sync"] in calls  # post-install pipeline ran


def test_add_multi_module_select(make_git_module_repo, host_pyproject) -> None:
    repo = make_git_module_repo(
        [
            ("simple_module_blog", "0.1.0", "modules/blog", False),
            ("simple_module_comments", "0.1.0", "modules/comments", False),
        ]
    )
    _, runner = _recorder()
    added = run_add(
        f"git+{repo.as_uri()}",
        pyproject=host_pyproject,
        select=["simple_module_comments"],
        exec_runner=runner,
    )
    assert added == ["simple_module_comments"]
    text = host_pyproject.read_text(encoding="utf-8")
    assert 'subdirectory = "modules/comments"' in text
    assert "simple_module_blog" not in text


def test_add_multi_module_all(make_git_module_repo, host_pyproject) -> None:
    repo = make_git_module_repo(
        [
            ("simple_module_blog", "0.1.0", "modules/blog", False),
            ("simple_module_comments", "0.1.0", "modules/comments", False),
        ]
    )
    _, runner = _recorder()
    added = run_add(
        f"git+{repo.as_uri()}",
        pyproject=host_pyproject,
        all_modules=True,
        exec_runner=runner,
    )
    assert sorted(added) == ["simple_module_blog", "simple_module_comments"]


def test_add_multi_module_without_selection_fails_listing_options(
    make_git_module_repo, host_pyproject, capsys
) -> None:
    repo = make_git_module_repo(
        [
            ("simple_module_blog", "0.1.0", "modules/blog", False),
            ("simple_module_comments", "0.1.0", "modules/comments", False),
        ]
    )
    _, runner = _recorder()
    with pytest.raises(typer.Exit):
        run_add(
            f"git+{repo.as_uri()}",
            pyproject=host_pyproject,
            assume_yes=True,  # non-interactive, no --module/--all
            exec_runner=runner,
        )
    err = capsys.readouterr().err
    assert "simple_module_blog" in err and "simple_module_comments" in err
    # nothing written on failure
    assert "tool.uv.sources" not in host_pyproject.read_text(encoding="utf-8")


def test_add_repo_without_entry_point_fails_with_hint(
    tmp_path, make_git_module_repo, host_pyproject, capsys
) -> None:
    repo = make_git_module_repo([], extra_pyproject_dirs=["lib"])
    _, runner = _recorder()
    with pytest.raises(typer.Exit):
        run_add(f"git+{repo.as_uri()}", pyproject=host_pyproject, exec_runner=runner)
    assert "entry-points.simple_module" in capsys.readouterr().err
    assert host_pyproject.read_text(encoding="utf-8") == HOST


def test_first_git_add_prints_security_notice(make_git_module_repo, host_pyproject, capsys) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.1.0", None, False)])
    _, runner = _recorder()
    run_add(f"git+{repo.as_uri()}", pyproject=host_pyproject, exec_runner=runner)
    out = capsys.readouterr().out
    assert "URL you chose" in out


def test_models_module_prints_migration_reminder(
    make_git_module_repo, host_pyproject, capsys
) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.1.0", None, True)])
    _, runner = _recorder()
    run_add(f"git+{repo.as_uri()}", pyproject=host_pyproject, exec_runner=runner)
    out = capsys.readouterr().out
    # The same message as create-module's next steps (GH #931).
    assert 'uv run smpy migrations new blog -m "add blog"' in out


@pytest.mark.parametrize("has_frontend", [True, False])
def test_add_says_to_install_before_restarting_dev_server_for_frontend_apps(
    make_git_module_repo, host_pyproject, capsys, has_frontend
) -> None:
    if has_frontend:
        (host_pyproject.parent / "client_app").mkdir()
    repo = make_git_module_repo([("simple_module_blog", "0.1.0", None, False)])
    _, runner = _recorder()
    run_add(f"git+{repo.as_uri()}", pyproject=host_pyproject, exec_runner=runner)
    out = capsys.readouterr().out
    if has_frontend:
        assert out.index("make install") < out.index("restart")
    else:
        assert "make install" not in out
        assert "restart it" in out


@pytest.mark.parametrize("step", ["gen-pages", "sync-js-deps", "gen-i18n"])
def test_add_reports_frontend_failure_after_writing_dependency(
    make_git_module_repo, host_pyproject, capsys, step
) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.1.0", None, False)])
    (host_pyproject.parent / "client_app").mkdir()

    def runner(cmd: list[str], cwd: Path) -> int:
        return int(cmd[:5] == ["uv", "run", "smpy", "host", step])

    with pytest.raises(typer.Exit):
        run_add(f"git+{repo.as_uri()}", pyproject=host_pyproject, exec_runner=runner)

    assert "simple_module_blog" in host_pyproject.read_text()
    err = capsys.readouterr().err
    command = f"uv run smpy host {step}"
    if step == "gen-i18n":
        command += " --skip-if-missing"
    assert f"`{command}` failed" in err
    assert "dependencies are already recorded in pyproject.toml" in err
    assert "rerun the original `smpy add` command" in err


def test_no_sync_writes_but_skips_pipeline(make_git_module_repo, host_pyproject) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.1.0", None, False)])
    calls, runner = _recorder()
    run_add(
        f"git+{repo.as_uri()}",
        pyproject=host_pyproject,
        no_sync=True,
        exec_runner=runner,
    )
    assert calls == []
    assert "simple_module_blog" in host_pyproject.read_text(encoding="utf-8")


def test_pypi_spec_adds_plain_dependency(host_pyproject) -> None:
    _, runner = _recorder()
    added = run_add(
        "simple_module_dashboard>=0.1,<1.0",
        pyproject=host_pyproject,
        exec_runner=runner,
    )
    assert added == ["simple_module_dashboard"]
    assert "simple_module_dashboard>=0.1,<1.0" in host_pyproject.read_text(encoding="utf-8")


def test_path_spec_adds_editable_source(tmp_path, make_git_module_repo, host_pyproject) -> None:
    repo = make_git_module_repo([("simple_module_local", "0.1.0", None, False)])
    _, runner = _recorder()
    added = run_add(str(repo), pyproject=host_pyproject, exec_runner=runner)
    assert added == ["simple_module_local"]
    text = host_pyproject.read_text(encoding="utf-8")
    assert "editable = true" in text


def test_add_nonexistent_path_is_one_clear_line(host_pyproject, capsys) -> None:
    with pytest.raises(typer.Exit) as exc:
        run_add("../nonexistent", pyproject=host_pyproject, no_sync=True)
    assert exc.value.exit_code == 1
    err = capsys.readouterr().err
    assert "path ../nonexistent does not exist" in err
    assert "entry point" not in err


def test_add_unknown_git_ref_lists_what_exists(
    make_git_module_repo, host_pyproject, capsys
) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.2.0", None, True)], tags=["v0.2.0"])
    with pytest.raises(typer.Exit):
        run_add(f"git+{repo.as_uri()}@v9.9.9", pyproject=host_pyproject, no_sync=True)
    err = capsys.readouterr().err
    assert "ref 'v9.9.9' not found" in err
    assert "tags: v0.2.0" in err and "branches: main" in err
    assert "Traceback" not in err


def test_unknown_ref_message_shows_the_newest_few_refs() -> None:
    tags = {f"v0.0.{n}" for n in range(1, 31)}
    text = _unknown_ref_message("https://x/y.git", RefNotFoundError("nope", tags, set()))
    assert "tags: v0.0.30, v0.0.29, v0.0.28," in text
    assert "v0.0.23 and 22 more; branches: none" in text


def test_add_unknown_commit_id_shows_gits_own_error(
    make_git_module_repo, host_pyproject, capsys
) -> None:
    repo = make_git_module_repo([("simple_module_blog", "0.2.0", None, True)])
    with pytest.raises(typer.Exit):
        run_add(f"git+{repo.as_uri()}@deadbeef", pyproject=host_pyproject, no_sync=True)
    err = capsys.readouterr().err
    assert err.startswith("ERROR: git fetch failed:")
    assert "Traceback" not in err and err.count("\n") == 1


def test_add_unreachable_repository_is_one_line(host_pyproject, tmp_path, capsys) -> None:
    missing = (tmp_path / "no-such-repo").as_uri()
    with pytest.raises(typer.Exit):
        run_add(f"git+{missing}", pyproject=host_pyproject, no_sync=True)
    err = capsys.readouterr().err
    assert err.startswith(("ERROR: git ls-remote failed:", "ERROR: git clone failed:"))
    assert "Traceback" not in err


@pytest.mark.parametrize("has_cli", [True, False])
def test_module_next_steps_mention_cli_schema_only_with_a_project_cli(has_cli, capsys) -> None:
    from simple_module_cli.cli import _echo_app_next_steps

    _echo_app_next_steps("orders", has_cli=has_cli)
    assert ("make cli-schema" in capsys.readouterr().out) is has_cli


@pytest.mark.parametrize("failure", ["unknown ref", "git error"])
def test_git_errors_never_print_the_token_in_the_url(tmp_path, capsys, failure):
    host = tmp_path / "pyproject.toml"
    host.write_text('[project]\nname = "app"\nversion = "0"\ndependencies = []\n')
    url = "https://x-access-token:ghs_SECRET@github.com/acme/mod.git"

    def git(args, **_kwargs):
        if failure == "git error":
            raise subprocess.CalledProcessError(
                128, ["git", *args], stderr=f"fatal: unable to access '{url}'"
            )
        return ""

    with pytest.raises(typer.Exit):
        run_add(f"git+{url}@no-such-tag", pyproject=host, no_sync=True, git_runner=git)
    err = capsys.readouterr().err
    assert err.startswith("ERROR: ")
    assert "ghs_SECRET" not in err
    assert "github.com/acme/mod.git" in err
