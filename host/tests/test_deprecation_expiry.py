"""Compat shims must not outlive their ``remove_in`` release (#515).

Every shim registers with ``simple_module_core.runtime.deprecation``; this imports them
all and fails once the installed framework version reaches a registered
``remove_in``. Reaching it forces a decision: delete the shim (and this entry's
import), or consciously move its date.
"""

from __future__ import annotations

import importlib
import json
import warnings
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path

import pytest
from packaging.version import Version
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


def test_layout_shims_discovers_framework_and_ignores_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules_dir = tmp_path / "modules"
    fw_dir = tmp_path / "framework"
    core_pkg = fw_dir / "core" / "simple_module_core"
    core_pkg.mkdir(parents=True)
    (core_pkg / "old_mod.py").write_text(
        'deprecated_module("simple_module_core.old_mod")\n'
        'sys.modules[__name__] = import_module("simple_module_core.eventing.old_mod")\n',
        encoding="utf-8",
    )
    pkg_shim = core_pkg / "migration_support"
    pkg_shim.mkdir()
    (pkg_shim / "__init__.py").write_text(
        'deprecated_module("simple_module_core.migration_support")\n'
        'sys.modules[__name__] = import_module("simple_module_core.migrations.support")\n',
        encoding="utf-8",
    )
    inertia_pkg = fw_dir / "inertia" / "simple_module_inertia"
    inertia_pkg.mkdir(parents=True)
    (inertia_pkg / "response.py").write_text(
        'warnings.warn("deprecated", category=DeprecationWarning, stacklevel=2)\n'
        'sys.modules[__name__] = import_module("simple_module_inertia.protocol.response")\n',
        encoding="utf-8",
    )
    fw_tests = fw_dir / "core" / "tests"
    fw_tests.mkdir(parents=True)
    (fw_tests / "test_fake_shim.py").write_text(
        'deprecated_module("ignored")\nsys.modules[__name__] = object()\n',
        encoding="utf-8",
    )
    modules_dir.mkdir(parents=True)
    monkeypatch.setitem(globals(), "_MODULES_DIR", modules_dir)
    monkeypatch.setitem(globals(), "_FRAMEWORK_DIR", fw_dir)
    assert _layout_shims() == [
        "simple_module_core.migration_support",
        "simple_module_core.old_mod",
        "simple_module_inertia.response",
    ]


def _register_all() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        for name in (*_SHIM_MODULES, *_layout_shims()):
            importlib.import_module(name)
    deprecate(
        "simple_module_inertia.response",
        remove_in="0.1.0",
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
        "simple_module_core.cors": {"new": "simple_module_core.web.cors", "remove_in": "0.1.0"},
        "simple_module_core.events": {
            "new": "simple_module_core.eventing.events",
            "remove_in": "0.1.0",
        },
    }
    live_after_removal = {
        "simple_module_core.events": {
            "new": "simple_module_core.eventing.events",
            "remove_in": "0.2.0",
        },
    }
    merged = merge_renames(existing, live_after_removal)
    assert merged["simple_module_core.cors"] == {
        "new": "simple_module_core.web.cors",
        "remove_in": "0.1.0",
    }
    assert merged["simple_module_core.events"]["remove_in"] == "0.2.0"


# Apps upgrade every few months, releases ship every few days: a removal version alone
# once gave them a week (#1496). Shims marked `_PROMISED_REMOVE_IN` also stay until
# `_PROMISED_UNTIL`. To release earlier, move their `remove_in` to the next minor and
# regenerate the JSON; then this guard no longer applies to them.
_PROMISED_REMOVE_IN = "0.1.0"
_PROMISED_UNTIL = date(2027, 3, 22)


def _removed_early(renames: dict[str, dict[str, str]], live: set[str], today: date) -> list[str]:
    """Old paths in the JSON, marked for the promised release, with no live shim before the date."""
    if today >= _PROMISED_UNTIL:
        return []
    return sorted(
        o for o, e in renames.items() if e["remove_in"] == _PROMISED_REMOVE_IN and o not in live
    )


def test_layout_shims_stay_until_the_promised_date() -> None:
    shipped = json.loads(_RENAMES_JSON.read_text(encoding="utf-8"))["renames"]
    gone = _removed_early(shipped, set(_layout_shims()), datetime.now(UTC).date())
    assert not gone, f"keep these shims until {_PROMISED_UNTIL}: {gone}"


def test_removed_early_reports_only_before_the_date() -> None:
    renames = {"pkg.a": {"remove_in": "0.1.0"}, "pkg.old": {"remove_in": "0.0.46"}}
    assert _removed_early(renames, set(), date(2027, 3, 21)) == ["pkg.a"]
    assert _removed_early(renames, {"pkg.a"}, date(2027, 3, 21)) == []
    assert _removed_early(renames, set(), _PROMISED_UNTIL) == []


def test_every_known_shim_is_registered() -> None:
    _register_all()
    assert {d.name for d in registered_deprecations()} >= _EXPECTED


def test_every_layout_shim_registers_its_old_path() -> None:
    _register_all()
    registered = {d.name for d in registered_deprecations()}
    assert set(_layout_shims()) <= registered


def test_layout_shims_leave_in_a_minor_release() -> None:
    patch = {
        o: e["remove_in"] for o, e in layout_renames().items() if Version(e["remove_in"]).micro
    }
    assert not patch, f"remove_in must be a minor release such as 0.2.0: {patch}"


def test_no_shim_outlives_its_remove_in_release() -> None:
    _register_all()
    expired = expired_deprecations(version("simple_module_core"))
    if expired:
        listing = "\n".join(f"  - {d.name} (remove_in {d.remove_in})" for d in expired)
        pytest.fail(
            "These deprecations reached their removal release; delete them (or move "
            f"remove_in on purpose). Shims marked {_PROMISED_REMOVE_IN} must stay until "
            f"{_PROMISED_UNTIL}: do not release {_PROMISED_REMOVE_IN} (or a pre-release) "
            "earlier, or move their remove_in to the next minor in the shim sources and run "
            "scripts/gen_import_renames.py (docs/framework/deprecations.md, "
            f"'How long a shim lives').\n{listing}"
        )
