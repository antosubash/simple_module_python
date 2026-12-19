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


# Explicit inventory of required framework layout shims: old -> (canonical, remove_in).
_FRAMEWORK_LAYOUT_SHIMS: dict[str, tuple[str, str]] = {
    # simple_module_core (6)
    "simple_module_core.events": ("simple_module_core.eventing.events", "0.0.55"),
    "simple_module_core.mail": ("simple_module_core.mailer.mail", "0.0.55"),
    "simple_module_core.i18n": ("simple_module_core.localization.i18n", "0.0.55"),
    "simple_module_core.deprecation": ("simple_module_core.runtime.deprecation", "0.0.55"),
    "simple_module_core.module": ("simple_module_core.modules.module", "0.0.55"),
    "simple_module_core.migration_support": (
        "simple_module_core.migrations.support",
        "0.0.55",
    ),
    # simple_module_db (7)
    "simple_module_db.session": ("simple_module_db.engine.session", "0.0.55"),
    "simple_module_db.base": ("simple_module_db.models.base", "0.0.55"),
    "simple_module_db.tenancy": ("simple_module_db.scoping.tenancy", "0.0.55"),
    "simple_module_db._core_walk": ("simple_module_db.scoping._core_walk", "0.0.55"),
    "simple_module_db.audit": ("simple_module_db.auditing.audit", "0.0.55"),
    "simple_module_db.migration_state": ("simple_module_db.schema.migration_state", "0.0.55"),
    "simple_module_db.stored_settings": ("simple_module_db.queries.stored_settings", "0.0.55"),
    # simple_module_hosting (11)
    "simple_module_hosting.app_builder": ("simple_module_hosting.boot.app_builder", "0.0.55"),
    "simple_module_hosting.settings": ("simple_module_hosting.config.settings", "0.0.55"),
    "simple_module_hosting._preapp_config": (
        "simple_module_hosting.config._preapp_config",
        "0.0.55",
    ),
    "simple_module_hosting.middleware": ("simple_module_hosting.pipeline.middleware", "0.0.55"),
    "simple_module_hosting._body_limit": ("simple_module_hosting.pipeline._body_limit", "0.0.55"),
    "simple_module_hosting.rate_limit_deps": (
        "simple_module_hosting.rate_limit.rate_limit_deps",
        "0.0.55",
    ),
    "simple_module_hosting.csrf": ("simple_module_hosting.auth.csrf", "0.0.55"),
    "simple_module_hosting.assets": ("simple_module_hosting.frontend.assets", "0.0.55"),
    "simple_module_hosting.i18n_manifest": (
        "simple_module_hosting.i18n.i18n_manifest",
        "0.0.55",
    ),
    "simple_module_hosting.logging": ("simple_module_hosting.observability.logging", "0.0.55"),
    "simple_module_hosting.leases": ("simple_module_hosting.locking.leases", "0.0.55"),
    # simple_module_test (9)
    "simple_module_test._schema": ("simple_module_test.db._schema", "0.0.55"),
    "simple_module_test.database": ("simple_module_test.db.database", "0.0.55"),
    "simple_module_test.fixtures": ("simple_module_test.app.fixtures", "0.0.55"),
    "simple_module_test.inertia": ("simple_module_test.web.inertia", "0.0.55"),
    "simple_module_test.layout": ("simple_module_test.app.layout", "0.0.55"),
    "simple_module_test.mail": ("simple_module_test.fakes.mail", "0.0.55"),
    "simple_module_test.session_cookie": ("simple_module_test.web.session_cookie", "0.0.55"),
    "simple_module_test.setup_wizard": ("simple_module_test.web.setup_wizard", "0.0.55"),
    "simple_module_test.tenant_client": ("simple_module_test.web.tenant_client", "0.0.55"),
}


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
    """Verify all live layout shims alias/warn and required framework shims stay intact."""
    required = {
        old: {"new": new, "remove_in": remove_in}
        for old, (new, remove_in) in _FRAMEWORK_LAYOUT_SHIMS.items()
    }
    discovered_fw = {name for name in _layout_shims() if name != "simple_module_inertia.response"}
    assert set(required) <= discovered_fw, (
        f"missing required framework layout shim(s): {sorted(set(required) - discovered_fw)}"
    )
    fw_roots = {
        "simple_module_core": _FRAMEWORK_DIR / "core" / "simple_module_core",
        "simple_module_db": _FRAMEWORK_DIR / "db" / "simple_module_db",
        "simple_module_hosting": _FRAMEWORK_DIR / "hosting" / "simple_module_hosting",
        "simple_module_test": _FRAMEWORK_DIR / "testing" / "simple_module_test",
    }
    for _old_name, (new_name, _remove_in) in _FRAMEWORK_LAYOUT_SHIMS.items():
        pkg_name, rel_mod = new_name.split(".", 1)
        assert (fw_roots[pkg_name] / (rel_mod.replace(".", "/") + ".py")).is_file(), new_name
    # Check every discovered shim (not just the 33 required ones), overriding required expectations.
    expected = {
        old: entry
        for old, entry in layout_renames().items()
        if old != "simple_module_inertia.response"
    }
    expected.update(required)
    db_pkg = fw_roots["simple_module_db"]
    hosting_pkg = fw_roots["simple_module_hosting"]
    testing_pkg = fw_roots["simple_module_test"]
    assert not (db_pkg / "migrations.py").exists()
    assert (db_pkg / "schema" / "migrations.py").is_file()
    assert (hosting_pkg / "boot" / "_boot_checks.py").is_file()
    assert not (testing_pkg / "inertia_page.py").exists()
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

expected = json.loads({json.dumps(json.dumps(expected))})
for old_name, meta in expected.items():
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
assert callable(simple_module_test.inertia_page)
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
