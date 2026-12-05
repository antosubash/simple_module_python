"""Vite's public base and hosting's manifest prefix describe the same mount."""

import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from simple_module_hosting.config.settings import Settings
from simple_module_hosting.frontend._inertia_setup import _ASSETS_PREFIX, setup_inertia
from simple_module_inertia.assets.manifest import entry_assets


def test_vite_plugin_base_matches_hosting_prefix():
    root = Path(__file__).resolve().parents[4]
    source = (root / "packages/vite-plugin/src/index.ts").read_text()
    match = re.search(r"const PRODUCTION_BASE = '([^']+)'", source)
    assert match is not None, "Vite plugin must name its production base"
    assert match[1] == f"/{_ASSETS_PREFIX}/"


@pytest.mark.parametrize("layout", ["host", "."])
def test_hosting_prefixes_relative_vite_manifest_entries_once(tmp_path, layout):
    host = tmp_path / layout
    (host / "templates").mkdir(parents=True)
    manifest = host / "static/dist/.vite/manifest.json"
    manifest.parent.mkdir(parents=True)
    # Vite keeps paths relative to outDir even with base=/static/dist/.
    manifest.write_text(
        json.dumps(
            {
                "main.tsx": {
                    "file": "assets/main.js",
                    "isEntry": True,
                    "css": ["assets/main.css"],
                    "imports": ["_shared.js"],
                },
                "_shared.js": {"file": "assets/shared.js", "css": ["assets/shared.css"]},
            }
        )
    )
    before = manifest.read_bytes()
    config = setup_inertia(FastAPI(), Settings(environment="production"), [], tmp_path)
    assert config is not None
    assets = entry_assets(config)
    assert assets.js == "/static/dist/assets/main.js"
    assert assets.css == ["/static/dist/assets/main.css", "/static/dist/assets/shared.css"]
    assert config.manifest_json_path == str(manifest)
    assert manifest.read_bytes() == before
