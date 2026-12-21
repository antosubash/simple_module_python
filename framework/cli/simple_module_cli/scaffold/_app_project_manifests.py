"""Dependency pins, ``.env`` DB URLs and ``pyproject.toml`` rewriting for ``smpy new``."""

from __future__ import annotations

from collections.abc import Sequence

from simple_module_cli.scaffold._lint_tooling import TY_REQUIREMENT
from simple_module_cli.scaffold.scaffolding import resolve_framework_version

_FRAMEWORK_VERSION = resolve_framework_version()

# Pin ``simple_module_cli`` as a dev dep so ``uv run smpy`` resolves to the
# project venv. The global ``uv tool`` install runs in its own isolated venv
# that can't see the project's plugin entry points (issue #134). The lint /
# test tooling (ruff, ty, pytest-*) backs the generated `make lint`/`make
# test` targets so a fresh app can run its own quality gates.
_APP_PY_DEV_DEPS = [
    f"simple_module_test=={_FRAMEWORK_VERSION}",
    f"simple_module_cli=={_FRAMEWORK_VERSION}",
    "pytest>=8.0",
    "pytest-asyncio>=0.24",
    "pytest-playwright>=0.7.2",
    # Floor: unpinned, uv backtracks playwright to 1.18 (GH #445).
    "playwright>=1.45",
    "ruff>=0.8",
    TY_REQUIREMENT,
]

_APP_NPM_DEPS = {
    "@simple-module-py/ui": _FRAMEWORK_VERSION,
    "@simple-module-py/i18n": _FRAMEWORK_VERSION,
    "react": "^19.0.0",
    "react-dom": "^19.0.0",
    "@inertiajs/react": "^3.7.0",
}
# Flat mode has no npm workspaces, so `client_app/package.json` is never
# installed — the root package.json seeded from these two dicts is the only
# manifest npm reads. It must therefore cover everything client_app needs to
# build, not just the framework pins: `vite.config.ts` imports
# `@tailwindcss/vite`, and `tsc` needs the @types packages. Keep this in step
# with templates/host/client_app/package.json.tpl.
_APP_NPM_DEV_DEPS = {
    "@simple-module-py/tsconfig": _FRAMEWORK_VERSION,
    "@simple-module-py/vite-plugin": _FRAMEWORK_VERSION,
    "@tailwindcss/vite": "^4.0.0",
    "@types/node": "^26.5.0",
    "@types/react": "^19.0.0",
    "@types/react-dom": "^19.0.0",
    "@vitejs/plugin-react": "^6.1.1",
    "tailwindcss": "^4.0.0",
    "typescript": "^7.0.2",
    # 8.4 needs @simple-module-py/ui without package self-imports (#1245).
    "vite": "^8.4.0",
}

# `@tailwindcss/typography` (pulled in by @simple-module-py/ui) pins
# postcss-selector-parser 6.0.10, which `npm audit` flags as a moderate ReDoS
# (GH #900). This repo's root package.json carries the same override.
_APP_NPM_OVERRIDES = {"postcss-selector-parser": "^6.1.5"}


def _db_url(db: str, db_name: str, *, flat: bool, password: str = "<POSTGRES_PASSWORD>") -> str:
    if db == "postgres":
        return f"postgresql+asyncpg://postgres:{password}@localhost:5432/{db_name}"
    # Workspace mode keeps the SQLite file next to host/'s alembic.ini so
    # `cd host && uvicorn` and `cd host && alembic` resolve the same path.
    return "sqlite+aiosqlite:///./app.db" if flat else "sqlite+aiosqlite:///./host/app.db"


def _rewrite_pyproject(
    text: str,
    deps: list[str],
    dev_deps: list[str],
    *,
    sources: Sequence[str] = (),
    project_name: str | None = None,
    ty_exclude: Sequence[str] = (),
) -> str:
    """Replace deps in a host ``pyproject.toml`` and pin workspace sources.

    ``sources`` lists ``simple_module_*`` packages that should resolve from
    the uv workspace (``modules/*``) instead of PyPI. Emits a
    ``[tool.uv.sources]`` block per entry. Empty in flat mode.

    ``project_name`` overrides ``[project].name`` — set in workspace mode
    so the host's package name differs from the workspace root's.

    ``ty_exclude`` lists directories ``ty check`` must skip. A flat host's
    ``cli/`` is a separate uv project whose dependencies are not in the host
    venv, so checking it from the root cannot resolve them.
    """
    import tomlkit

    doc = tomlkit.parse(text)
    project = doc.setdefault("project", tomlkit.table())
    if project_name is not None:
        project["name"] = project_name
    project["dependencies"] = list(deps)
    groups = doc.setdefault("dependency-groups", tomlkit.table())
    groups["dev"] = list(dev_deps)
    if sources:
        tool = doc.setdefault("tool", tomlkit.table())
        uv_table = tool.setdefault("uv", tomlkit.table())
        uv_sources = uv_table.setdefault("sources", tomlkit.table())
        for src in sources:
            uv_sources[src] = {"workspace": True}
    if ty_exclude:
        tool = doc.setdefault("tool", tomlkit.table())
        ty_table = tool.setdefault("ty", tomlkit.table())
        ty_table.setdefault("src", tomlkit.table())["exclude"] = list(ty_exclude)
    return tomlkit.dumps(doc)


def disable_test_tenancy(text: str) -> str:
    """Set ``sm_test_multi_tenant = false`` in the pytest table of a ``pyproject.toml``.

    ``simple_module_test`` turns multi-tenancy on in its ``settings`` fixture by
    default. An app scaffolded without tenancy would then test a different app
    than the one it runs: the row policies treat every caller as anonymous.
    """
    import tomlkit

    doc = tomlkit.parse(text)
    tool = doc.setdefault("tool", tomlkit.table(is_super_table=True))
    pytest_table = tool.setdefault("pytest", tomlkit.table(is_super_table=True))
    options = pytest_table.setdefault("ini_options", tomlkit.table())
    options["sm_test_multi_tenant"] = False
    return tomlkit.dumps(doc)
