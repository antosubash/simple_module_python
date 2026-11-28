"""Run a deterministic, size-balanced shard of the pytest suite.

Partitions discovered test files across ``--total`` shards using longest-
processing-time-first bin packing by file byte size. Files that share an
``xdist_group("...")`` marker stay in the same shard so cross-file worker
serialization is preserved.

Usage:
    uv run python scripts/pytest_shard.py --shard 1 --total 4 -- -n 4 --dist loadgroup
    uv run python scripts/pytest_shard.py --shard 1 --total 2 --paths tests/e2e -- -m e2e
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

_XDIST_GROUP_RE = re.compile(r"""xdist_group\(\s*["']([^"']+)["']""")
_SUBPROCESS_RE = re.compile(r"\bsubprocess\.(?:run|Popen|check_output|check_call)\b")
# Subprocess-spawning tests are much slower per byte than in-process tests;
# add a synthetic weight so they spread evenly across shards.
_SUBPROCESS_BYTE_WEIGHT = 25_000


def _is_test_file(path: Path) -> bool:
    name = path.name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _is_excluded(rel_posix: str, excludes: tuple[str, ...]) -> bool:
    for prefix in excludes:
        norm = prefix.rstrip("/")
        if rel_posix == norm or rel_posix.startswith(f"{norm}/"):
            return True
    return False


def discover_test_files(
    root: Path,
    *,
    paths: list[str] | None = None,
    excludes: tuple[str, ...] = (),
) -> list[Path]:
    """Return sorted repo-relative test file paths from pyproject testpaths or ``paths``."""
    if paths:
        search_roots = paths
    else:
        pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        search_roots = pyproject["tool"]["pytest"]["ini_options"]["testpaths"]

    found: set[Path] = set()
    for raw in search_roots:
        target = root / raw
        if target.is_file() and _is_test_file(target):
            rel = target.relative_to(root)
            if not _is_excluded(rel.as_posix(), excludes):
                found.add(rel)
            continue
        if not target.is_dir():
            continue
        for candidate in target.rglob("*.py"):
            if not _is_test_file(candidate):
                continue
            rel = candidate.relative_to(root)
            if not _is_excluded(rel.as_posix(), excludes):
                found.add(rel)
    return sorted(found, key=lambda p: p.as_posix())


def _file_xdist_group(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    match = _XDIST_GROUP_RE.search(text)
    return match.group(1) if match else None


def _file_weight(path: Path) -> int:
    size = path.stat().st_size
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return size
    return size + len(_SUBPROCESS_RE.findall(text)) * _SUBPROCESS_BYTE_WEIGHT


def assign_shards(root: Path, files: list[Path], total: int) -> list[list[Path]]:
    """Partition ``files`` into ``total`` cost-balanced, deterministic shards."""
    if total < 1:
        raise ValueError(f"total shards must be >= 1 (got {total})")

    grouped: dict[str, list[Path]] = {}
    units: list[list[Path]] = []
    for rel in files:
        group = _file_xdist_group(root / rel)
        if group is not None:
            grouped.setdefault(group, []).append(rel)
        else:
            units.append([rel])
    for group in sorted(grouped):
        units.append(sorted(grouped[group], key=lambda p: p.as_posix()))

    weighted: list[tuple[int, str, list[Path]]] = []
    for unit in units:
        size = sum(_file_weight(root / rel) for rel in unit)
        weighted.append((size, unit[0].as_posix(), unit))
    weighted.sort(key=lambda item: (-item[0], item[1]))

    shards: list[list[Path]] = [[] for _ in range(total)]
    loads = [0] * total
    for size, _key, unit in weighted:
        idx = min(range(total), key=lambda i: (loads[i], i))
        shards[idx].extend(unit)
        loads[idx] += size

    for shard in shards:
        shard.sort(key=lambda p: p.as_posix())
    return shards


def select_shard(
    root: Path,
    *,
    shard: int,
    total: int,
    paths: list[str] | None = None,
    excludes: tuple[str, ...] = (),
) -> list[Path]:
    """Return the test files belonging to 1-indexed ``shard`` of ``total``."""
    if not 1 <= shard <= total:
        raise ValueError(f"shard must be between 1 and {total} (got {shard})")
    files = discover_test_files(root, paths=paths, excludes=excludes)
    return assign_shards(root, files, total)[shard - 1]


def parse_args(argv: list[str] | None = None) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, required=True, help="1-indexed shard number")
    parser.add_argument("--total", type=int, required=True, help="Total number of shards")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root (default: parent of scripts/)",
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        default=None,
        help="Explicit test roots instead of pyproject.toml testpaths",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Repo-relative file or directory prefix to exclude (repeatable)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_only",
        help="Print selected test file paths instead of running pytest",
    )
    args, extra = parser.parse_known_args(argv)
    if extra and extra[0] == "--":
        extra = extra[1:]
    return args, extra


def main(argv: list[str] | None = None) -> int:
    args, pytest_args = parse_args(argv)
    selected = select_shard(
        args.root,
        shard=args.shard,
        total=args.total,
        paths=args.paths,
        excludes=tuple(args.exclude),
    )
    if args.list_only:
        for rel in selected:
            print(rel.as_posix())
        return 0
    if not selected:
        print(f"Shard {args.shard}/{args.total}: no test files assigned, skipping pytest.")
        return 0
    cmd = [sys.executable, "-m", "pytest", *pytest_args, *(p.as_posix() for p in selected)]
    print(f"Shard {args.shard}/{args.total}: running {len(selected)} test file(s)", flush=True)
    return subprocess.run(cmd, cwd=args.root, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
