"""Host-owned TypeScript projects for modules without an authored config."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from collections.abc import Sequence
from pathlib import Path

from simple_module_core import get_module_package_name

from simple_module_hosting.frontend._generated_files import _write_if_changed
from simple_module_hosting.frontend.assets import ModuleAssets


def _link(target: Path, path: Path) -> None:
    """Keep source links in the host tree so npm exports resolve normally."""
    if path.is_symlink() or path.is_junction():
        if path.resolve() == target.resolve():
            return
        if path.is_junction():
            path.rmdir()
        else:
            path.unlink()
    if path.exists():
        raise ValueError(f"Expected a generated source link at {path}; remove it and retry")
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # Directory junctions don't require Windows developer mode or admin rights.
        from _winapi import CreateJunction

        CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def _has_typescript(package: Path) -> bool:
    return any(package.rglob("*.tsx")) or any(package.rglob("*.ts"))


def check_local_coverage(assets: Sequence[ModuleAssets], repo_root: Path) -> None:
    """Refuse to silently skip an uninstalled workspace module with frontend sources."""
    packages = {asset.package_dir.resolve() for asset in assets}
    for project in (repo_root / "modules").glob("*/pyproject.toml"):
        data = tomllib.loads(project.read_text(encoding="utf-8"))
        entries = data.get("project", {}).get("entry-points", {}).get("simple_module", {})
        roots = [
            project.parent.joinpath(*get_module_package_name(value.split(":")[0]).split("."))
            for value in entries.values()
        ]
        # A missing entry point must not hide an ordinary module directory either.
        if not roots:
            roots.append(project.parent / project.parent.name)
        for package in set(roots):
            if package.resolve() not in packages and (
                (project.parent / "tsconfig.json").is_file() or _has_typescript(package)
            ):
                raise ValueError(
                    f"{project.parent}: frontend module not discovered; run uv sync --all-packages"
                )


def _strip_jsonc(raw: str) -> str:
    """Strip JSONC line/block comments and trailing commas without corrupting strings."""
    out: list[str] = []
    i = 0
    n = len(raw)
    in_string = False
    while i < n:
        ch = raw[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    no_comments = "".join(out)
    # Remove trailing commas before closing } or ] outside strings.
    return re.sub(r",(\s*[}\]])", r"\1", no_comments)


def _read_jsonc(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(_strip_jsonc(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _resolve_extends_path(base_dir: Path, spec: str) -> Path | None:
    if not spec.startswith((".", "/")):
        return None
    candidate = (base_dir / spec).resolve()
    if candidate.is_file():
        return candidate
    if not candidate.suffix:
        with_json = candidate.with_suffix(".json")
        if with_json.is_file():
            return with_json
    if candidate.is_dir() and (candidate / "tsconfig.json").is_file():
        return candidate / "tsconfig.json"
    return None


def _effective_tsconfig_paths(
    tsconfig_path: Path, seen: set[Path] | None = None
) -> tuple[dict[str, list[str]], bool]:
    """Return effective rebased ``paths`` and whether ``#host/*`` is already configured."""
    resolved = tsconfig_path.resolve()
    visited = set() if seen is None else seen
    if resolved in visited:
        return {}, False
    visited.add(resolved)
    data = _read_jsonc(resolved)
    if data is None:
        return {}, False

    merged: dict[str, list[str]] = {}
    has_host = False
    extends = data.get("extends")
    parents = (
        [extends] if isinstance(extends, str) else extends if isinstance(extends, list) else []
    )
    for parent_spec in parents:
        if not isinstance(parent_spec, str):
            continue
        parent_path = _resolve_extends_path(resolved.parent, parent_spec)
        if parent_path is None:
            continue
        parent_paths, parent_has_host = _effective_tsconfig_paths(parent_path, visited)
        merged.update(parent_paths)
        has_host = has_host or parent_has_host

    compiler = data.get("compilerOptions")
    if isinstance(compiler, dict):
        base_url = compiler.get("baseUrl")
        anchor = (
            (resolved.parent / base_url).resolve()
            if isinstance(base_url, str) and base_url
            else resolved.parent
        )
        raw_paths = compiler.get("paths")
        if isinstance(raw_paths, dict):
            # A config declaring ``paths`` replaces inherited ``paths`` in TypeScript.
            merged = {}
            has_host = "#host/*" in raw_paths
            for key, targets in raw_paths.items():
                if isinstance(key, str) and isinstance(targets, list):
                    merged[key] = [
                        (anchor / target).resolve().as_posix()
                        if isinstance(target, str) and not Path(target).is_absolute()
                        else target
                        for target in targets
                        if isinstance(target, str)
                    ]
    return merged, has_host


def _module_compiler_options(output_dir: Path) -> dict[str, object]:
    """Compiler options for generated module tsconfigs, ensuring ``#host/*`` resolves."""
    options: dict[str, object] = {"preserveSymlinks": True}
    effective_paths, has_host = _effective_tsconfig_paths(output_dir / "tsconfig.json")
    if not has_host:
        effective_paths["#host/*"] = [f"{output_dir.as_posix()}/*"]
        options["paths"] = effective_paths
    return options


def write_module_tsconfigs(assets: Sequence[ModuleAssets], output_dir: Path) -> list[Path]:
    """Return authored overrides or generate defaults, without writing into modules."""
    output_dir = output_dir.resolve()
    generated = output_dir / ".module-tsconfig"
    configs = []
    aliases = {}
    for asset in assets:
        if asset.npm_name:
            if not re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", asset.npm_name) or any(
                part in {".", ".."} for part in asset.npm_name.split("/")
            ):
                raise ValueError(f"Invalid module npm name: {asset.npm_name!r}")
            aliases[asset.npm_name] = asset.package_dir
    alias_dir = generated / "node_modules"
    # Remove only links owned by this generator; never traverse a module target.
    if alias_dir.is_dir():
        for link in [*alias_dir.glob("*"), *alias_dir.glob("@*/*")]:
            if (link.is_symlink() or link.is_junction()) and link.relative_to(
                alias_dir
            ).as_posix() not in aliases:
                link.rmdir() if link.is_junction() else link.unlink()
    for name, target in aliases.items():
        _link(target, alias_dir / name)
    for asset in assets:
        package = asset.package_dir
        # Namespace packages can be several directories below their owning project.
        project = package.parents[asset.package_name.count(".")]
        candidates = [package / "tsconfig.json"]
        if (project / "pyproject.toml").is_file():
            candidates.append(project / "tsconfig.json")
        override = next((path for path in candidates if path.is_file()), None)
        if override is not None:
            configs.append(override)
            continue
        if not _has_typescript(package):
            continue
        linked = (
            alias_dir / asset.npm_name if asset.npm_name else generated / "src" / asset.package_name
        )
        _link(package, linked)
        config = {
            "extends": str(output_dir / "tsconfig.json"),
            "compilerOptions": _module_compiler_options(output_dir),
            "include": [str(linked / "**/*.ts"), str(linked / "**/*.tsx")],
            "exclude": [
                str(linked / "**/node_modules/**"),
                "**/*.test.*",
                "**/*.spec.*",
                "**/test-dom.tsx",
                "**/page-tests/**",
            ],
        }
        path = generated / f"{asset.package_name}.json"
        payload = json.dumps(config, indent=2) + "\n"
        _write_if_changed(path, payload)
        configs.append(path)
    return list(dict.fromkeys(configs))


def run_typecheck(
    assets: Sequence[ModuleAssets], host_dir: Path, repo_root: Path, *, installed_only: bool = False
) -> int:
    """Check the host and each module, propagating the first compiler failure."""
    npx = shutil.which("npx")
    if npx is None:
        raise ValueError("npx not found on PATH")
    if not installed_only:
        check_local_coverage(assets, repo_root.resolve())
    configs = [host_dir.resolve() / "tsconfig.json"]
    configs.extend(write_module_tsconfigs(assets, host_dir))
    for config in configs:
        print(f"tsc -p {config}", flush=True)
        result = subprocess.run(
            [npx, "--no-install", "tsc", "--noEmit", "-p", str(config)], cwd=host_dir
        )
        if result.returncode:
            return result.returncode
    return 0
