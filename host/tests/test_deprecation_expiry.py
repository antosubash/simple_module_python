"""Compat shims must not outlive their ``remove_in`` release (#515).

Every shim registers with ``simple_module_core.runtime.deprecation``; this imports them
all and fails once the installed framework version reaches a registered
``remove_in``. Reaching it forces a decision: delete the shim (and this entry's
import), or consciously move its date.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import warnings
from importlib.metadata import version
from pathlib import Path

import pytest
from simple_module_core.runtime.deprecation import (
    deprecate,
    expired_deprecations,
    registered_deprecations,
)
from simple_module_test.app.layout import is_layout_shim

# Modules whose import registers a deprecation (shim modules and call-site shims).
_SHIM_MODULES: tuple[str, ...] = (
    "simple_module_core.modules._auth_providers",
    "background_tasks.core.invalidation_channel",
)
_EXPECTED = {
    "ModuleBase._is_auth_provider",
    "global Redis invalidation channel bridge",
}


_REPO_ROOT = Path(__file__).resolve().parents[2]
_MODULES_DIR = _REPO_ROOT / "modules"
_FRAMEWORK_DIR = _REPO_ROOT / "framework"
_NON_SOURCE_PARTS = frozenset(
    {"tests", "templates", "skills", "__pycache__", "node_modules", ".venv"}
)


def _layout_shims() -> list[str]:
    """Old import paths left behind by module/framework layout moves."""
    found: list[str] = []
    roots = (
        (_MODULES_DIR, lambda parts: parts[0] == parts[1]),
        (_FRAMEWORK_DIR, lambda parts: len(parts) >= 3 and parts[1].startswith("simple_module_")),
    )
    for base_dir, matches_package in roots:
        for path in sorted(base_dir.glob("*/*/**/*.py")):
            rel_parts = path.relative_to(base_dir).parts
            if not matches_package(rel_parts) or any(p in _NON_SOURCE_PARTS for p in rel_parts):
                continue
            if is_layout_shim(path):
                mod_parts = path.relative_to(base_dir).with_suffix("").parts[1:]
                if mod_parts and mod_parts[-1] == "__init__":
                    mod_parts = mod_parts[:-1]
                found.append(".".join(mod_parts))
    return found


def _register_all() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        for name in (*_SHIM_MODULES, *_layout_shims()):
            importlib.import_module(name)
    deprecate(
        "simple_module_inertia.response",
        remove_in="0.0.55",
        use="simple_module_inertia.protocol.response",
    )


def layout_renames() -> dict[str, dict[str, str]]:
    """The ``smpy fix-imports`` table: every layout shim's old path -> new path."""
    _register_all()
    by_name = {d.name: d for d in registered_deprecations()}
    shims = sorted(set(_layout_shims()))
    return {
        old: {"new": by_name[old].use or "", "remove_in": by_name[old].remove_in} for old in shims
    }


_RENAMES_JSON = _REPO_ROOT / "framework/cli/simple_module_cli/updates/import_renames.json"


def test_fix_imports_table_matches_layout_shims() -> None:
    shipped = json.loads(_RENAMES_JSON.read_text(encoding="utf-8"))["renames"]
    live = layout_renames()
    stale = {old: expected for old, expected in live.items() if shipped.get(old) != expected}
    assert not stale, "run: uv run python scripts/gen_import_renames.py"
    for old, entry in shipped.items():
        assert isinstance(entry.get("new"), str) and entry["new"], f"invalid new path for {old}"
        assert isinstance(entry.get("remove_in"), str) and entry["remove_in"], (
            f"invalid remove_in for {old}"
        )


def test_gen_import_renames_preserves_removed_shims() -> None:
    import sys

    scripts_dir = str(_REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    merge_renames = importlib.import_module("gen_import_renames").merge_renames

    existing = {
        "simple_module_core.cors": {"new": "simple_module_core.web.cors", "remove_in": "0.0.55"},
        "simple_module_core.events": {
            "new": "simple_module_core.eventing.events",
            "remove_in": "0.0.55",
        },
    }
    live_after_removal = {
        "simple_module_core.events": {
            "new": "simple_module_core.eventing.events",
            "remove_in": "0.0.56",
        },
    }
    merged = merge_renames(existing, live_after_removal)
    assert merged["simple_module_core.cors"] == {
        "new": "simple_module_core.web.cors",
        "remove_in": "0.0.55",
    }
    assert merged["simple_module_core.events"]["remove_in"] == "0.0.56"


def test_every_known_shim_is_registered() -> None:
    _register_all()
    assert {d.name for d in registered_deprecations()} >= _EXPECTED


def test_every_layout_shim_registers_its_old_path() -> None:
    _register_all()
    registered = {d.name for d in registered_deprecations()}
    assert set(_layout_shims()) <= registered


def test_no_shim_outlives_its_remove_in_release() -> None:
    _register_all()
    expired = expired_deprecations(version("simple_module_core"))
    if expired:
        listing = "\n".join(f"  - {d.name} (remove_in {d.remove_in})" for d in expired)
        pytest.fail(
            "These deprecations reached their removal release; delete them (or move "
            f"remove_in on purpose):\n{listing}"
        )


def test_all_layout_shims_alias_warn_and_keep_unshimmed_roots_clean() -> None:
    """Verify every layout shim aliases, warns, and leaves unshimmed roots clean in one process."""
    renames = {
        old: entry
        for old, entry in layout_renames().items()
        if old != "simple_module_inertia.response"
    }
    script = f"""
import importlib
import importlib.util
import json
import sys
import warnings

# Check simple_module_inertia.response first so we verify it does not pull in simple_module_core.
for _ in range(2):
    sys.modules.pop("simple_module_inertia.response", None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        legacy = importlib.import_module("simple_module_inertia.response")
    assert len(caught) == 1, caught
    assert caught[0].category is DeprecationWarning
    assert str(caught[0].message) == (
        "simple_module_inertia.response is deprecated and will be removed in "
        "0.0.55; use simple_module_inertia.protocol.response instead"
    )
    canonical = importlib.import_module("simple_module_inertia.protocol.response")
    assert legacy is canonical
    assert sys.modules["simple_module_inertia.response"] is canonical
    root_inertia = importlib.import_module("simple_module_inertia")
    assert legacy.InertiaResponse is root_inertia.InertiaResponse
    assert "simple_module_core" not in sys.modules

from simple_module_core.runtime.deprecation import registered_deprecations

renames = json.loads({json.dumps(json.dumps(renames))})
for old_name, meta in renames.items():
    new_name = meta["new"]
    expected_remove_in = meta["remove_in"]
    new_mod = importlib.import_module(new_name)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        old_mod = importlib.import_module(old_name)
    assert old_mod is new_mod, f"{{old_name}} did not alias {{new_name}}"
    assert any(
        item.category is DeprecationWarning and f"{{old_name}} is deprecated" in str(item.message)
        for item in caught
    ), f"{{old_name}} did not emit DeprecationWarning"
    entry = next(d for d in registered_deprecations() if d.name == old_name)
    assert entry.remove_in == expected_remove_in, old_name
    assert entry.use == new_name, old_name

# Unshimmed roots must stay absent / unshadowed.
assert importlib.util.find_spec("simple_module_hosting._boot_checks") is None
assert importlib.util.find_spec("simple_module_db.migrations") is None
import simple_module_test

helper = simple_module_test.inertia_page
assert callable(helper)
assert importlib.util.find_spec("simple_module_test.inertia_page") is None
module = importlib.import_module("simple_module_test.web.inertia_page")
importlib.import_module("simple_module_test.plugin")
assert simple_module_test.inertia_page is helper is module.inertia_page
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
