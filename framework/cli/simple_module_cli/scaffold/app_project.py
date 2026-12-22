"""Greenfield ``simple-module new`` scaffolding.

Wraps :func:`simple_module_cli.scaffold.scaffolding.create_host` (and, in
workspace mode, :func:`create_workspace`) with the opinionated bits —
module-list resolution from the CLI catalog, secret generation, DB URL
selection, ``pyproject.toml`` / ``package.json`` rewriting, and
post-scaffold recipe application.

Lives in its own module to keep ``scaffolding.py`` under the per-file
line cap and to make the surface area of "host scaffold" vs "app
scaffold" obvious to readers.
"""

from __future__ import annotations

import json as _json
import secrets as _secrets
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from simple_module_cli.scaffold._app_project_manifests import (
    _APP_NPM_DEPS,
    _APP_NPM_DEV_DEPS,
    _APP_NPM_OVERRIDES,
    _APP_PY_DEV_DEPS,
    _FRAMEWORK_VERSION,
    _db_url,
    _rewrite_pyproject,
    disable_test_tenancy,
)
from simple_module_cli.scaffold._env import set_env_key
from simple_module_cli.scaffold._local_env import (
    add_postgres_password_placeholder,
    comment_out_env_key,
    write_local_env,
)
from simple_module_cli.scaffold.case import to_kebab_case, to_pascal_case, to_snake_case
from simple_module_cli.scaffold.cli_assets import scaffold_cli_package
from simple_module_cli.scaffold.docker_assets import scaffold_docker_assets
from simple_module_cli.scaffold.recipes import RECIPES, ScaffoldCtx, _optional_template_root
from simple_module_cli.scaffold.scaffolding import (
    SAFE_PRESERVED_NAMES,
    _module_to_pypi_name,
    create_host,
    create_module,
    create_workspace,
)
from simple_module_cli.sources.catalog import CATALOG, PRESETS, expand_deps

__all__ = ["create_app_project"]

_SAMPLE_MODULE_NAME = "hello"
_SAMPLE_MODULE_PKG = _module_to_pypi_name(_SAMPLE_MODULE_NAME)

# Files the host template ships that the workspace template re-emits at
# the project root. Host copies are stripped in workspace mode.
_HOST_FILES_OWNED_BY_WORKSPACE = (
    ".env.example",
    ".gitignore",
    ".python-version",
    "README.md",
    "Makefile",
)


def create_app_project(
    target: Path,
    *,
    name: str,
    db: str = "sqlite",
    tenancy: bool = False,
    selected: Sequence[str] | None = None,
    flat: bool = False,
    include_cli: bool = True,
    cli_name: str | None = None,
    sample: bool = True,
) -> tuple[Path, list[Path]]:
    """Greenfield ``simple-module new`` scaffold.

    Workspace mode (default) lays down a uv + npm workspace at ``target/``
    with the host under ``target/host/`` and a sample module under
    ``target/modules/hello/``. Flat mode keeps the legacy single-host layout.
    Tolerates ``SAFE_PRESERVED_NAMES`` at ``target`` (leftovers from
    ``git init`` / ``gh repo create`` / IDE setup); other pre-existing
    entries raise ``FileExistsError``.

    Returns ``(host_dir, preserved)`` — the host directory (``target`` in
    flat mode, ``target/host`` in workspace mode) and the paths whose
    scaffold copy was skipped because the user already had one.
    """
    chosen = list(selected) if selected is not None else list(PRESETS["standard"])
    if include_cli and "api_tokens" not in chosen:
        chosen.append("api_tokens")
    resolved, _added = expand_deps(chosen)

    display_names = [to_pascal_case(CATALOG[m].display) for m in resolved]
    host_dir = target if flat else target / "host"
    preserved: list[Path] = []
    if not flat:
        preserved.extend(
            create_workspace(
                target,
                name=name,
                framework_version=_FRAMEWORK_VERSION,
                preserve_existing=SAFE_PRESERVED_NAMES,
                include_cli=include_cli,
            )
        )
    preserved.extend(
        create_host(
            host_dir,
            name=name,
            modules=display_names,
            framework_version=_FRAMEWORK_VERSION,
            preserve_existing=SAFE_PRESERVED_NAMES if flat else frozenset(),
            flat=flat,
        )
    )
    if not flat:
        _strip_workspace_owned_files(host_dir)

    py_deps = [f"simple_module_hosting=={_FRAMEWORK_VERSION}"] + [
        f"{CATALOG[m].package}=={_FRAMEWORK_VERSION}" for m in resolved
    ]

    workspace_sources: list[str] = []
    if not flat and sample:
        _scaffold_sample_module(target, tenancy=tenancy)
        py_deps.append(_SAMPLE_MODULE_PKG)
        workspace_sources.append(_SAMPLE_MODULE_PKG)
    elif not flat:
        _prepare_empty_modules_dir(target)

    # Generated secrets go to the gitignored .env, never the committed
    # .env.example (GH #441) — see write_local_env below.
    secret_keys = ["SM_SECRET_KEY"]
    db_name = to_snake_case(name)
    env_path = target / ".env.example"
    env_text = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    for key in secret_keys:
        env_text = comment_out_env_key(env_text, key)
    local_overrides: dict[str, str] = {}
    if db == "postgres":
        # The compose `postgres` service takes its password from .env, and
        # the dev SM_DATABASE_URL must match it (GH #444).
        env_text = add_postgres_password_placeholder(env_text)
        password = _secrets.token_urlsafe(24)
        local_overrides = {
            "POSTGRES_PASSWORD": password,
            "SM_DATABASE_URL": _db_url(db, db_name, flat=flat, password=password),
        }
    env_text = set_env_key(env_text, "SM_DATABASE_URL", _db_url(db, db_name, flat=flat))
    env_text = set_env_key(env_text, "SM_MULTI_TENANT", "true" if tenancy else "false")
    env_path.write_text(env_text, encoding="utf-8")

    host_pyproject = host_dir / "pyproject.toml"
    text = host_pyproject.read_text(encoding="utf-8")
    # Workspace mode needs the host's [project].name distinct from the
    # workspace root's, otherwise uv refuses with "two workspace members
    # are both named ...". Flat mode keeps the user's exact name.
    project_name = None if flat else f"{to_kebab_case(name)}-host"
    text = _rewrite_pyproject(
        text,
        py_deps,
        _APP_PY_DEV_DEPS,
        sources=workspace_sources,
        project_name=project_name,
        ty_exclude=["cli"] if flat and include_cli else (),
    )
    host_pyproject.write_text(text, encoding="utf-8")
    if not tenancy:
        # Tests follow the app. A workspace runs pytest from its root; a flat app is its own root.
        for manifest in {host_pyproject, target / "pyproject.toml"}:
            manifest.write_text(
                disable_test_tenancy(manifest.read_text(encoding="utf-8")), encoding="utf-8"
            )
    if flat or not sample:
        _seed_smoke_test(target)

    pkg_path = target / "package.json"
    pkg_data: dict[str, Any] = (
        _json.loads(pkg_path.read_text(encoding="utf-8"))
        if pkg_path.exists()
        else {"name": to_kebab_case(name), "private": True, "type": "module"}
    )
    if flat:
        # The workspace template already emits a top-level package.json
        # with workspaces; flat mode has none, so seed one with the
        # framework npm pins so `npm install` resolves at the root.
        pkg_data.setdefault("dependencies", {}).update(_APP_NPM_DEPS)
        pkg_data.setdefault("devDependencies", {}).update(_APP_NPM_DEV_DEPS)
    # npm reads `overrides` only from the root package.json, in both layouts.
    pkg_data.setdefault("overrides", {}).update(_APP_NPM_OVERRIDES)
    pkg_path.write_text(_json.dumps(pkg_data, indent=2) + "\n", encoding="utf-8")

    ctx = ScaffoldCtx(name=name, db=db, tenancy=tenancy, selected=tuple(resolved))
    for mod_name in resolved:
        recipe_key = CATALOG[mod_name].recipe
        if recipe_key is not None and recipe_key in RECIPES:
            RECIPES[recipe_key].apply(target, ctx)

    scaffold_docker_assets(target, ctx, flat=flat)
    if include_cli:
        scaffold_cli_package(
            target,
            app_name=name,
            framework_version=_FRAMEWORK_VERSION,
            cli_name=cli_name,
            flat=flat,
        )
    # Last, so .env picks up every key the recipes added to .env.example.
    write_local_env(target, secret_keys=secret_keys, overrides=local_overrides)

    return host_dir, preserved


def _strip_workspace_owned_files(host_dir: Path) -> None:
    """Drop host copies of files the workspace root owns in workspace mode."""
    for relpath in _HOST_FILES_OWNED_BY_WORKSPACE:
        (host_dir / relpath).unlink(missing_ok=True)


def _seed_smoke_test(target: Path) -> None:
    """Give an app without a sample module one test: pytest fails when it collects none."""
    dest = target / "tests" / "test_smoke.py"
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_optional_template_root("test_smoke.py"), dest)


def _prepare_empty_modules_dir(target: Path) -> None:
    """``--no-sample``: keep ``modules/`` (the workspace globs it) without the sample in it."""
    modules_dir = target / "modules"
    modules_dir.mkdir(exist_ok=True)
    (modules_dir / ".gitkeep").touch()
    readme = target / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8")
        text = text.replace(
            "    └── hello/         # Sample module — add more with `uv run smpy create-module`.\n",
            "",
        )
        readme.write_text(text, encoding="utf-8")


def _scaffold_sample_module(target: Path, *, tenancy: bool = False) -> None:
    sample_dest = target / "modules" / _SAMPLE_MODULE_NAME
    if sample_dest.exists():
        return
    # Pin the sample's framework deps to the exact framework version so the
    # workspace resolves (the template's >=1.0,<2.0 ranges don't exist on PyPI
    # pre-1.0). See GH #195.
    # The sample lives inside the workspace, so it gets no per-module .github/:
    # GitHub only reads workflows from the repo root, where the template's
    # .github/ would be dead anyway. See GH #210.
    create_module(
        sample_dest,
        name=_SAMPLE_MODULE_NAME,
        framework_version=_FRAMEWORK_VERSION,
        standalone=False,
        tenancy=tenancy,
    )
    _seed_static_dist_placeholder(sample_dest / _SAMPLE_MODULE_NAME / "static" / "dist")


def _seed_static_dist_placeholder(static_dist: Path) -> None:
    # Hatch's force-include resolves at build time even for editable installs;
    # an empty placeholder keeps `uv sync` from failing before vite build runs.
    static_dist.mkdir(parents=True, exist_ok=True)
    (static_dist / ".gitkeep").touch()
