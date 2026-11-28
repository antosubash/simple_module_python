"""Tests for deterministic pytest sharding used by CI."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import pytest_shard as shard

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_test(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return Path(rel)


def test_shards_partition_every_file_disjointly_and_deterministically(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["pkg_a/tests", "pkg_b/tests"]\n',
        encoding="utf-8",
    )
    created = [
        _write_test(tmp_path, f"pkg_a/tests/test_{i}.py", "x = 1\n" * (10 * (i + 1)))
        for i in range(6)
    ] + [
        _write_test(tmp_path, f"pkg_b/tests/sub/test_{i}.py", "y = 2\n" * (5 * (i + 1)))
        for i in range(4)
    ]
    # Non-test helper file must not be discovered.
    _write_test(tmp_path, "pkg_a/tests/helpers.py", "def h(): pass\n")

    first_run = [shard.select_shard(tmp_path, shard=i, total=4) for i in range(1, 5)]
    second_run = [shard.select_shard(tmp_path, shard=i, total=4) for i in range(1, 5)]
    assert first_run == second_run

    flattened = [p for bucket in first_run for p in bucket]
    assert len(flattened) == len(created)
    assert set(flattened) == set(created)
    assert all(bucket for bucket in first_run)


def test_xdist_group_files_stay_in_one_shard(tmp_path: Path) -> None:
    files = [
        _write_test(
            tmp_path,
            "tests/test_a.py",
            'import pytest\npytestmark = pytest.mark.xdist_group("shared-stack")\n'
            + ("a = 1\n" * 50),
        ),
        _write_test(
            tmp_path,
            "tests/test_b.py",
            'import pytest\npytestmark = pytest.mark.xdist_group("shared-stack")\n'
            + ("b = 1\n" * 50),
        ),
        _write_test(tmp_path, "tests/test_c.py", "c = 1\n" * 100),
    ]
    shards = shard.assign_shards(tmp_path, files, total=2)
    a_shard = next(i for i, bucket in enumerate(shards) if Path("tests/test_a.py") in bucket)
    b_shard = next(i for i, bucket in enumerate(shards) if Path("tests/test_b.py") in bucket)
    assert a_shard == b_shard


def test_exclude_drops_matching_files_and_directories(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
    )
    _write_test(tmp_path, "tests/test_unit.py", "def test_ok(): pass\n")
    _write_test(tmp_path, "tests/e2e/test_browser.py", "def test_e2e(): pass\n")
    _write_test(tmp_path, "tests/test_skip_me.py", "def test_skip(): pass\n")

    found = shard.discover_test_files(
        tmp_path,
        excludes=("tests/e2e", "tests/test_skip_me.py"),
    )
    assert found == [Path("tests/test_unit.py")]


def test_empty_shard_returns_zero_without_invoking_pytest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_test(tmp_path, "tests/test_only.py", "def test_ok(): pass\n")

    def boom(*args, **kwargs):
        raise AssertionError("pytest must not be called for an empty shard")

    monkeypatch.setattr(shard.subprocess, "run", boom)
    rc = shard.main(["--shard", "2", "--total", "2", "--root", str(tmp_path), "--paths", "tests"])
    assert rc == 0


def test_repo_default_shards_are_complete_and_balanced() -> None:
    excludes = (
        "tests/e2e",
        "tests/perf",
        "tests/benchmarks",
        "framework/cli/tests/tooling/test_module_css_build.py",
    )
    all_files = shard.discover_test_files(REPO_ROOT, excludes=excludes)
    buckets = shard.assign_shards(REPO_ROOT, all_files, total=4)
    assert sum(len(b) for b in buckets) == len(all_files)
    assert set().union(*buckets) == set(all_files)
    weights = [sum(shard._file_weight(REPO_ROOT / p) for p in b) for b in buckets]
    # Greedy LPT packing should keep shard weights within 10% of each other.
    assert max(weights) <= min(weights) * 1.10
