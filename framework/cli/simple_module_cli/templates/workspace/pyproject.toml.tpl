[project]
name = "{{HOST_PYPI_NAME}}"
version = "0.1.0"
description = "SimpleModule application workspace root"
requires-python = ">=3.12"
# The app itself, so a plain `uv sync` here installs the host's dependencies
# (every module wired into it) instead of uninstalling them (GH #916). The host
# is `package = false`, so it is not installed itself. `make install` also
# syncs the members the host does not list yet.
dependencies = ["{{HOST_PYPI_NAME}}-host"]

# Workspace root: not built or installed itself.
[tool.uv]
package = false

[tool.uv.sources]
{{HOST_PYPI_NAME}}-host = { workspace = true }

# uv workspace — `host/` is the application; modules/* are workspace
# members so you can iterate on them without publishing to PyPI. Add a
# `[tool.uv.sources]` entry in host/pyproject.toml for each in-repo
# module: `simple_module_<name> = { workspace = true }`.
[tool.uv.workspace]
members = ["host", "modules/*"]

# Dev tooling for `make test` / `make lint`. These live in the workspace
# root's dependency-group (synced by default by `uv sync --all-packages`)
# so the shared venv that `make test`/`lint`/`doctor` run against has them.
[dependency-groups]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.24",
    "pytest-playwright>=0.7.2",
    # Without a floor uv backtracks playwright to 1.18 (2022) to dodge a pyee
    # pin, which pytest-playwright cannot load (GH #445).
    "playwright>=1.45",
    "ruff>=0.8",
    "{{TY_REQUIREMENT}}",
    # Provides the build_test_app / fake_event_bus fixtures (pytest11 plugin).
    "simple_module_test=={{FRAMEWORK_VERSION}}",
    # `uv run smpy`: without it here a plain `uv sync` uninstalls the CLI, and
    # `uv run smpy` falls through to any older smpy on PATH (GH #929).
    "simple_module_cli=={{FRAMEWORK_VERSION}}",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
markers = [
    "e2e: end-to-end tests requiring a live browser",
]
addopts = "-m 'not e2e'"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "W", "F", "I", "N", "UP", "B", "SIM", "C4", "RET", "PTH", "PIE", "RUF"]
ignore = [
    "B008",  # Depends() in default args is idiomatic FastAPI
    "B027",  # Empty methods in ABC without @abstractmethod — used for optional hooks
]

# SQLModel declares fields with plain Python types even though at runtime they
# become SQLAlchemy InstrumentedAttributes (.in_(), .ilike(), ==, ...). ty can't
# see through this, so ORM query expressions trip these rules with false
# positives — real bugs still surface in tests.
[tool.ty.rules]
missing-attribute = "ignore"
missing-union-attribute = "ignore"
unsupported-operator = "ignore"
unknown-argument = "ignore"
no-matching-overload = "ignore"
invalid-argument-type = "ignore"
invalid-assignment = "ignore"
