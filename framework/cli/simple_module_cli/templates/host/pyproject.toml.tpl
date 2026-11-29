[project]
name = "{{HOST_PYPI_NAME}}"
version = "0.1.0"
description = "SimpleModule host application"
requires-python = ">=3.12"
dependencies = [
    "simple_module_core>=1.0,<2.0",
    "simple_module_db>=1.0,<2.0",
    "simple_module_hosting>=1.0,<2.0",
    "simple_module_settings>=1.0,<2.0",
    # 1.16.3 added the `module` runner host/alembic.ini's post-write hooks use.
    "alembic>=1.16.3",
    "uvicorn[standard]>=0.34",
{{MODULE_DEPS}}
]

# Migrations use ruff; make gen/dev and module verify need this host's own CLI.
# `smpy new` replaces this group with the app's full dev tooling.
[dependency-groups]
dev = ["ruff>=0.8", "simple_module_cli>=1.0,<2.0"]

# Host is an application, not a distributable package.
[tool.uv]
package = false

# Quality-gate config for `make test` / `make lint`. In a workspace scaffold
# the same config also lives at the workspace root (where those targets run);
# in a flat scaffold this host dir *is* the project root.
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
