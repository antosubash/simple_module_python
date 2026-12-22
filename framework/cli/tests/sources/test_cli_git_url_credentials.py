"""``smpy add``/``update`` never print a credential from a git URL."""

from __future__ import annotations

import subprocess

import pytest
import typer
from simple_module_cli.commands.add_cmd import run_add
from simple_module_cli.commands.update_cmd import run_update

_HOST = "github.com/acme/mod.git"


def _failing_git(url: str):
    def git(args, **_kwargs):
        raise subprocess.CalledProcessError(
            128,
            ["git", *args],
            stderr=f"warning: redirecting to {url}\nfatal: '{url}'",
        )

    return git


def _no_refs(args, **_kwargs):
    return ""


@pytest.fixture
def host(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text('[project]\nname = "app"\nversion = "0"\ndependencies = []\n')
    return path


def _add_error(host, capsys, spec: str, git=None) -> str:
    with pytest.raises(typer.Exit):
        run_add(spec, pyproject=host, no_sync=True, assume_yes=True, git_runner=git)
    captured = capsys.readouterr()
    assert captured.err.startswith("ERROR: ") and captured.err.count("\n") == 1
    return captured.out + captured.err


@pytest.mark.parametrize(
    "userinfo",
    ["x-access-token:SECRET", "SECRET", "SECRET:", ":SECRET", "u:SECRET%40a%2Fb", "u:x@SECRET"],
)
@pytest.mark.parametrize("failure", ["unknown ref", "git error", "no module", "no module in dir"])
def test_add_errors_hide_the_credential(host, capsys, userinfo, failure) -> None:
    url = f"https://{userinfo}@{_HOST}"
    suffix = {"unknown ref": "@no-such-tag", "no module in dir": "#subdirectory=x"}.get(failure, "")
    git = _failing_git(url) if failure == "git error" else _no_refs
    output = _add_error(host, capsys, f"git+{url}{suffix}", git)
    assert "SECRET" not in output
    assert _HOST in output


@pytest.mark.parametrize(
    "spec",
    [
        f"https://u:SECRET@{_HOST}",  # no git+
        f"mod @ git+https://u:SECRET@{_HOST}",
        f"git+u:SECRET@{_HOST}",  # no scheme
        f"git+https://u:a/SECRET@{_HOST}",  # raw characters that end the host part
        f"git+https://u:a#SECRET@{_HOST}",
        f"git+https://u:a?SECRET@{_HOST}",
        f"git+https://u:SECRET@[::1/{_HOST}",
        f"git+https://{_HOST}#token=SECRET",
    ],
)
def test_add_refuses_a_malformed_spec_without_quoting_it(host, capsys, spec) -> None:
    assert "SECRET" not in _add_error(host, capsys, spec, _no_refs)


def test_add_explains_a_colon_before_the_path(host, capsys) -> None:
    error = _add_error(host, capsys, "git+ssh://git@github.com:acme/mod.git", _no_refs)
    assert "write host/path, not host:path" in error


def test_update_reports_a_git_failure_in_one_line_without_the_credential(host, capsys) -> None:
    url = f"https://u:SECRET@{_HOST}"
    host.write_text(
        '[project]\nname = "app"\nversion = "0"\ndependencies = ["simple_module_x>=1"]\n'
        f'[tool.uv.sources]\nsimple_module_x = {{ git = "{url}", tag = "v1.0.0" }}\n'
    )
    with pytest.raises(typer.Exit):
        run_update(host, dry_run=True, git_runner=_failing_git(url))
    err = capsys.readouterr().err
    assert err.startswith("ERROR: git ls-remote failed:") and err.count("\n") == 1
    assert "SECRET" not in err
