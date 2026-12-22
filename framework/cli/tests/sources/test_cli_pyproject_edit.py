"""Tests for host pyproject.toml editing (deps + [tool.uv.sources])."""

from __future__ import annotations

from pathlib import Path

import pytest
from simple_module_cli.sources.git_source import RefInfo
from simple_module_cli.sources.pyproject_edit import (
    dep_constraint,
    git_sources,
    has_git_sources,
    load_pyproject,
    save_pyproject,
    write_dependency,
    write_git_source,
    write_path_source,
)

BASE = (
    "# host config\n"
    '[project]\nname = "myhost"\nversion = "0.1.0"\n'
    "dependencies = [\n"
    '    "fastapi>=0.110",  # keep\n'
    '    "simple_module_core>=0.1,<1.0",\n'
    "]\n"
)


def _doc(tmp_path: Path, text: str = BASE):
    p = tmp_path / "pyproject.toml"
    p.write_text(text, encoding="utf-8")
    return p, load_pyproject(p)


def test_write_dependency_adds_and_replaces(tmp_path: Path) -> None:
    p, doc = _doc(tmp_path)
    assert write_dependency(doc, "simple_module_blog", ">=0.2.0,<1.0") is True
    assert write_dependency(doc, "simple_module_blog", ">=0.2.0,<1.0") is False
    assert write_dependency(doc, "simple_module_blog", ">=0.3.0,<1.0") is True
    save_pyproject(p, doc)
    out = p.read_text(encoding="utf-8")
    assert "simple_module_blog>=0.3.0,<1.0" in out
    assert out.count("simple_module_blog") == 1
    assert "# keep" in out  # tomlkit round-trip preserves comments


def test_write_git_source_variants(tmp_path: Path) -> None:
    p, doc = _doc(tmp_path)
    write_git_source(
        doc,
        "simple_module_blog",
        url="https://github.com/x/repo",
        ref_info=RefInfo("tag", "v0.2.0"),
        subdirectory="modules/blog",
    )
    save_pyproject(p, doc)
    text = p.read_text(encoding="utf-8")
    assert "[tool.uv.sources]" in text
    assert 'git = "https://github.com/x/repo"' in text
    assert 'tag = "v0.2.0"' in text
    assert 'subdirectory = "modules/blog"' in text

    _, doc2 = _doc(tmp_path, p.read_text(encoding="utf-8"))
    assert has_git_sources(doc2) is True
    assert "simple_module_blog" in git_sources(doc2)


def test_branch_and_rev_and_default_keys(tmp_path: Path) -> None:
    p, doc = _doc(tmp_path)
    write_git_source(doc, "a", url="u", ref_info=RefInfo("branch", "main"), subdirectory=None)
    write_git_source(doc, "b", url="u", ref_info=RefInfo("rev", "abc123"), subdirectory=None)
    write_git_source(doc, "c", url="u", ref_info=RefInfo("default", None), subdirectory=None)
    save_pyproject(p, doc)
    text = p.read_text(encoding="utf-8")
    assert 'branch = "main"' in text
    assert 'rev = "abc123"' in text
    # default ref → bare git source, no pin key
    assert text.count("tag =") == 0


def test_write_path_source(tmp_path: Path) -> None:
    p, doc = _doc(tmp_path)
    write_path_source(doc, "simple_module_local", path="../local_mod")
    save_pyproject(p, doc)
    text = p.read_text(encoding="utf-8")
    assert 'path = "../local_mod"' in text
    assert "editable = true" in text


def test_dep_constraint_and_no_git_sources(tmp_path: Path) -> None:
    _, doc = _doc(tmp_path)
    assert dep_constraint(doc, "simple_module_core") == ">=0.1,<1.0"
    assert dep_constraint(doc, "absent") is None
    assert has_git_sources(doc) is False


@pytest.mark.parametrize(
    ("suffix", "constraint", "keep", "expected_suffix"),
    [
        # smpy update: a version bump keeps extras and marker (#735).
        (
            '[s3]>=0.1; python_version >= "3.12"',
            ">=0.2,<1",
            True,
            '[s3]>=0.2,<1; python_version >= "3.12"',
        ),
        ("[s3]>=0.1", "", True, "[s3]"),
        ('>=0.1; python_version >= "3.12"', ">=0.2", True, '>=0.2; python_version >= "3.12"'),
        # smpy add: the given declaration replaces the old one.
        ("[s3]>=0.1", "[redis]>=0.2", False, "[redis]>=0.2"),
        ('[s3]>=0.1; python_version >= "3.12"', "==1.0", False, "==1.0"),
    ],
)
def test_version_edit_preserves_requirement_metadata(
    tmp_path: Path, suffix: str, constraint: str, keep: bool, expected_suffix: str
) -> None:
    _, doc = _doc(
        tmp_path,
        BASE.replace(
            "simple_module_core>=0.1,<1.0", "simple_module_core" + suffix.replace('"', '\\"')
        ),
    )
    assert write_dependency(doc, "simple_module_core", constraint, keep_extras_and_marker=keep)
    assert doc["project"]["dependencies"][1] == "simple_module_core" + expected_suffix
    assert not write_dependency(doc, "simple_module_core", constraint, keep_extras_and_marker=keep)


def test_dependency_constraint_excludes_extras_and_marker(tmp_path: Path) -> None:
    _, doc = _doc(
        tmp_path,
        BASE.replace(
            "simple_module_core>=0.1,<1.0",
            "simple_module_core[s3]>=0.1,<1.0; python_version < '3.12'",
        ),
    )
    assert dep_constraint(doc, "simple_module_core") == ">=0.1,<1.0"


def test_new_sources_table_stays_above_the_comment_of_the_next_table(tmp_path: Path) -> None:
    text = (
        '[project]\nname = "h"\nversion = "0.1.0"\ndependencies = []\n\n'
        "[tool.uv]\npackage = false\n\n"
        "# Quality-gate config for the pytest table below.\n"
        "# Second comment line.\n"
        '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
    )
    p, doc = _doc(tmp_path, text)
    write_path_source(doc, "simple_module_local", path="../local_mod")
    save_pyproject(p, doc)
    out = p.read_text(encoding="utf-8")
    assert out.index("[tool.uv.sources]") < out.index("# Quality-gate")
    assert out.index("# Second comment line.") < out.index("[tool.pytest.ini_options]")
    assert "\n\n# Quality-gate" in out  # the comment still introduces its own table
    assert "[tool.pytest.ini_options]\nasyncio_mode" in out
    assert load_pyproject(p)["tool"]["uv"]["sources"]["simple_module_local"]["path"]


def test_existing_sources_table_is_extended_in_place(tmp_path: Path) -> None:
    text = (
        '[project]\nname = "h"\nversion = "0.1.0"\ndependencies = []\n\n'
        '[tool.uv.sources]\nfirst = { path = "../a" }\n\n# note\n[tool.other]\nx = 1\n'
    )
    p, doc = _doc(tmp_path, text)
    write_path_source(doc, "second", path="../b")
    save_pyproject(p, doc)
    out = p.read_text(encoding="utf-8")
    assert out.index("second") < out.index("# note") < out.index("[tool.other]")
