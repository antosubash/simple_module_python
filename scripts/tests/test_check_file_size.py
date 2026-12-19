"""Tests for the file-size enforcement script."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from check_file_size import (
    DEFAULT_EXEMPT_GLOBS,
    count_lines,
    find_violations,
    is_test_file,
    main,
)


def test_count_lines_handles_empty_and_trailing_newline(tmp_path: Path) -> None:
    empty = tmp_path / "empty.py"
    empty.write_text("", encoding="utf-8")
    one = tmp_path / "one.py"
    one.write_text("print('hi')\n", encoding="utf-8")
    two = tmp_path / "two.py"
    two.write_text("a\n\n", encoding="utf-8")
    assert (count_lines(empty), count_lines(one), count_lines(two)) == (0, 1, 2)


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        ("a.test.ts", True),
        ("a.spec.tsx", True),
        ("tests-js/helper.ts", True),
        ("tests/test_root.py", True),
        ("modules/users/tests/oauth/test_login.py", True),
        ("modules/settings/tests-js/helpers.ts", True),
        ("packages/ui/src/components/Button.test.tsx", True),
        ("packages/ui/src/lib/api.spec.ts", True),
        ("modules/users/users/service.py", False),
        ("packages/ui/src/components/Button.tsx", False),
        ("Button.test.tsx/index.ts", False),
        ("my_tests/foo.py", False),
    ],
)
def test_is_test_file(rel: str, expected: bool) -> None:
    assert is_test_file(Path(rel)) is expected


def test_find_violations_enforces_suffixes_exemptions_and_sort(tmp_path: Path) -> None:
    small = tmp_path / "small.py"
    small.write_text("a\n" * 301, encoding="utf-8")
    big = tmp_path / "big.py"
    big.write_text("a\n" * 500, encoding="utf-8")
    edge = tmp_path / "edge.py"
    edge.write_text("a\n" * 300, encoding="utf-8")
    doc = tmp_path / "big.md"
    doc.write_text("a\n" * 500, encoding="utf-8")
    exempt_dir = tmp_path / "packages/ui/src/components/ui"
    exempt_dir.mkdir(parents=True)
    exempt = exempt_dir / "sidebar.tsx"
    exempt.write_text("a\n" * 500, encoding="utf-8")
    ghost = tmp_path / "missing.py"

    violations = find_violations(
        [small, big, edge, doc, exempt, ghost],
        max_lines=300,
        exemptions=DEFAULT_EXEMPT_GLOBS,
        root=tmp_path,
    )
    assert violations == [(big, 500), (small, 301)]


def test_find_violations_uses_higher_limit_for_tests(tmp_path: Path) -> None:
    prod_ok = tmp_path / "modules/users/users/ok.py"
    prod_ok.parent.mkdir(parents=True)
    prod_ok.write_text("a\n" * 300, encoding="utf-8")

    prod = tmp_path / "modules/users/users/service.py"
    prod.write_text("a\n" * 301, encoding="utf-8")

    root_js_test = tmp_path / "a.test.ts"
    root_js_test.write_text("a\n" * 600, encoding="utf-8")

    root_spec_over = tmp_path / "a.spec.tsx"
    root_spec_over.write_text("a\n" * 601, encoding="utf-8")

    root_tests_js = tmp_path / "tests-js/helper.ts"
    root_tests_js.parent.mkdir(parents=True)
    root_tests_js.write_text("a\n" * 600, encoding="utf-8")

    py_root_test = tmp_path / "tests/test_root.py"
    py_root_test.parent.mkdir(parents=True)
    py_root_test.write_text("a\n" * 600, encoding="utf-8")

    py_mod_test = tmp_path / "modules/users/tests/test_mod.py"
    py_mod_test.parent.mkdir(parents=True)
    py_mod_test.write_text("a\n" * 601, encoding="utf-8")

    js_test = tmp_path / "packages/ui/src/Button.test.tsx"
    js_test.parent.mkdir(parents=True)
    js_test.write_text("a\n" * 600, encoding="utf-8")

    js_helper = tmp_path / "modules/users/tests-js/helper.ts"
    js_helper.parent.mkdir(parents=True)
    js_helper.write_text("a\n" * 601, encoding="utf-8")

    violations = find_violations(
        [
            prod_ok,
            prod,
            root_js_test,
            root_spec_over,
            root_tests_js,
            py_root_test,
            py_mod_test,
            js_test,
            js_helper,
        ],
        max_lines=300,
        test_max_lines=600,
        exemptions=DEFAULT_EXEMPT_GLOBS,
        root=tmp_path,
    )
    assert violations == [
        (root_spec_over, 601),
        (py_mod_test, 601),
        (js_helper, 601),
        (prod, 301),
    ]


def test_main_flags_override_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prod = tmp_path / "app.py"
    prod.write_text("a\n" * 150, encoding="utf-8")
    test_file = tmp_path / "tests/test_app.py"
    test_file.parent.mkdir()
    test_file.write_text("a\n" * 450, encoding="utf-8")

    assert main(["--root", str(tmp_path), "--no-git", "--max", "200"]) == 0
    assert main(["--root", str(tmp_path), "--no-git", "--max", "200", "--test-max", "450"]) == 0
    assert main(["--root", str(tmp_path), "--no-git", "--max", "200", "--test-max", "449"]) == 1
    out = capsys.readouterr().out
    assert "test_app.py" in out and "450" in out


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _init_repo(root: Path) -> None:
    _git(["init"], root)
    _git(["config", "user.email", "test@example.com"], root)
    _git(["config", "user.name", "Test"], root)
    _git(["config", "commit.gpgsign", "false"], root)


def test_default_git_scan_catches_untracked_and_skips_ignored(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_repo(tmp_path)
    (tmp_path / "tracked.py").write_text("a\n" * 320, encoding="utf-8")
    _git(["add", "tracked.py"], tmp_path)
    _git(["commit", "-m", "init"], tmp_path)

    (tmp_path / "untracked.py").write_text("a\n" * 330, encoding="utf-8")
    (tmp_path / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("a\n" * 340, encoding="utf-8")

    exit_code = main(["--root", str(tmp_path)])
    out = capsys.readouterr().out
    assert exit_code == 1
    assert "tracked.py" in out
    assert "untracked.py" in out, "untracked-but-not-ignored file must be scanned (#204)"
    assert "ignored.py" not in out, "gitignored files stay out of scope"
