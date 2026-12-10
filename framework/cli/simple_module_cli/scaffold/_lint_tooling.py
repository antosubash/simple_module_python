"""Values that keep a scaffolded app passing its own ``make lint`` (GH #896)."""

from __future__ import annotations

# Limit new apps to the ty minor series this repo is tested on so minor/major
# upgrades are checked before reaching freshly scaffolded apps.
# ``test_scaffold_lint_tooling.py`` fails once ``uv.lock`` moves past it.
TY_REQUIREMENT = "ty>=1.3.0,<1.4.0"

# Apps turn ty's ``invalid-assignment`` off, so this ignore would be reported as
# unused there; only a module inside the framework repo, which checks the rule,
# gets it.
MODEL_CONFIG_TY_IGNORE = "  # ty: ignore[invalid-assignment]"
