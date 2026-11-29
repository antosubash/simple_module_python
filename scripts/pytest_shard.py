"""Run a deterministic, cost-balanced shard of the pytest suite.

Partitions discovered test files across ``--total`` shards using longest-
processing-time-first bin packing by file byte size plus a subprocess weight.
Files that share an ``xdist_group(...)`` marker stay in the same shard so
cross-file worker serialization is preserved.

Usage:
    uv run python scripts/pytest_shard.py --shard 1 --total 4 -- -n 4 --dist loadgroup
    uv run python scripts/pytest_shard.py --shard 1 --total 2 --paths tests/e2e -- -m e2e
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

_XDIST_GROUP_RE = re.compile(r"""xdist_group\(\s*(?:name\s*=\s*)?["']([^"']+)["']""")
_SUBPROCESS_RE = re.compile(r"\bsubprocess\.(?:run|Popen|check_output|check_call)\b")
# Subprocess-spawning tests are much slower per byte than in-process tests;
# add a synthetic weight so they spread evenly across shards.
_SUBPROCESS_BYTE_WEIGHT = 25_000


def _is_test_file(path: Path) -> bool:
    name = path.name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _is_excluded(rel_posix: str, normalized_excludes: tuple[str, ...]) -> bool:
    return any(
        rel_posix == prefix or rel_posix.startswith(f"{prefix}/") for prefix in normalized_excludes
    )


def _normalize_rel(root: Path, path: Path) -> Path:
    """Normalize ``..`` segments lexically without dereferencing symlinks."""
    norm_root = Path(os.path.normpath(root.absolute()))
    norm_path = Path(os.path.normpath(path.absolute()))
    return norm_path.relative_to(norm_root)


def discover_test_files(
    root: Path,
    *,
    paths: list[str] | None = None,
    excludes: tuple[str, ...] = (),
) -> list[Path]:
    """Return sorted repo-relative test file paths from pyproject testpaths or ``paths``."""
    explicit = paths is not None
    if paths:
        search_roots = paths
    else:
        pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        search_roots = pyproject["tool"]["pytest"]["ini_options"]["testpaths"]

    normalized_excludes = tuple(prefix.rstrip("/") for prefix in excludes if prefix.rstrip("/"))
    found: set[Path] = set()
    for raw in search_roots:
        target = Path(os.path.normpath((root / raw).absolute()))
        if not target.exists():
            if explicit:
                raise FileNotFoundError(f"explicit test path does not exist: {raw}")
            continue
        if target.is_file() and _is_test_file(target):
            rel = _normalize_rel(root, target)
            if not _is_excluded(rel.as_posix(), normalized_excludes):
                found.add(rel)
            continue
        if not target.is_dir():
            continue
        for candidate in target.rglob("*.py"):
            if not _is_test_file(candidate):
                continue
            rel = _normalize_rel(root, candidate)
            if not _is_excluded(rel.as_posix(), normalized_excludes):
                found.add(rel)
    if not found:
        raise ValueError("no test files discovered for the given roots and excludes")
    return sorted(found, key=lambda p: p.as_posix())


def _inspect_file(path: Path) -> tuple[int, set[str]]:
    """Return (weight, xdist_group_names) in a single read."""
    size = path.stat().st_size
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return size, set()
    weight = size + len(_SUBPROCESS_RE.findall(text)) * _SUBPROCESS_BYTE_WEIGHT
    groups = set(_XDIST_GROUP_RE.findall(text))
    return weight, groups


def assign_shards(root: Path, files: list[Path], total: int) -> list[list[Path]]:
    """Partition ``files`` into ``total`` cost-balanced, deterministic shards."""
    if total < 1:
        raise ValueError(f"total shards must be >= 1 (got {total})")

    parent: list[int] = list(range(len(files)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    weights: list[int] = []
    group_owner: dict[str, int] = {}
    for idx, rel in enumerate(files):
        weight, groups = _inspect_file(root / rel)
        weights.append(weight)
        for group in groups:
            if group in group_owner:
                union(group_owner[group], idx)
            else:
                group_owner[group] = idx

    components: dict[int, list[int]] = {}
    for idx in range(len(files)):
        components.setdefault(find(idx), []).append(idx)

    weighted: list[tuple[int, str, list[Path]]] = []
    for indices in components.values():
        unit = sorted((files[i] for i in indices), key=lambda p: p.as_posix())
        unit_weight = sum(weights[i] for i in indices)
        weighted.append((unit_weight, unit[0].as_posix(), unit))
    weighted.sort(key=lambda item: (-item[0], item[1]))

    shards: list[list[Path]] = [[] for _ in range(total)]
    loads = [0] * total
    for unit_weight, _key, unit in weighted:
        idx = min(range(total), key=lambda i: (loads[i], i))
        shards[idx].extend(unit)
        loads[idx] += unit_weight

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
    if total < 1:
        raise ValueError(f"total shards must be >= 1 (got {total})")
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
    try:
        selected = select_shard(
            args.root,
            shard=args.shard,
            total=args.total,
            paths=args.paths,
            excludes=tuple(args.exclude),
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"pytest_shard error: {exc}", file=sys.stderr)
        return 2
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
