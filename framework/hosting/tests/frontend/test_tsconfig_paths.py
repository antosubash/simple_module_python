"""JSONC, extends-chain, and baseUrl resolution for host tsconfig paths (#1223)."""

from __future__ import annotations

import json
from pathlib import Path

from simple_module_hosting.frontend._tsconfig_paths import strip_jsonc
from simple_module_hosting.frontend.assets import ModuleAssets
from simple_module_hosting.frontend.module_tsconfig import write_module_tsconfigs


def _asset(package: Path) -> ModuleAssets:
    return ModuleAssets(
        name="Orders",
        package_name="orders",
        package_dir=package,
        pages_dir=package / "pages",
        theme_css=None,
        styles_css=None,
    )


def test_host_jsonc_extends_and_base_url_paths_are_preserved(tmp_path):
    # Quoted punctuation must survive trailing-comma stripping intact.
    parsed = json.loads(strip_jsonc('{"paths": {"alias,}/*": ["./folder,]/*",],},}'))
    assert parsed == {"paths": {"alias,}/*": ["./folder,]/*"]}}

    package = tmp_path / "site-packages" / "orders"
    package.mkdir(parents=True)
    (package / "widget.ts").write_text("export const value = 1")
    output = tmp_path / "host" / "client_app"
    output.mkdir(parents=True)
    (tmp_path / "host" / "tsconfig.base.json").write_text(
        "{\n"
        "  /* block comment */\n"
        '  "compilerOptions": {\n'
        '    "baseUrl": "./client_app/src", // inline comment\n'
        '    "paths": { "#host/*": ["./client_app/alt/*"] },\n'
        "  },\n"
        "}\n"
    )
    (tmp_path / "host" / "tsconfig.override.json").write_text(
        '{"compilerOptions": {"paths": {"@/*": ["./*"],}}}\n'
    )
    # Array extends: later override replaces earlier paths (dropping #host/*),
    # while inheriting baseUrl from base.json.
    (output / "tsconfig.json").write_text(
        '{"extends": ["../tsconfig.base.json", "../tsconfig.override.json"],}\n'
    )

    (config,) = write_module_tsconfigs([_asset(package)], output)
    data = json.loads(config.read_text())
    assert data["compilerOptions"]["paths"] == {
        "@/*": [f"{(output / 'src').as_posix()}/*"],
        "#host/*": [f"{output.as_posix()}/*"],
    }


def test_diamond_extends_bom_and_package_tsconfig_field(tmp_path):
    package = tmp_path / "site-packages" / "orders"
    package.mkdir(parents=True)
    (package / "widget.ts").write_text("export const value = 1")
    output = tmp_path / "host" / "client_app"
    output.mkdir(parents=True)

    pkg = tmp_path / "host" / "node_modules" / "shared-cfg"
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text('{"name": "shared-cfg", "tsconfig": "./custom.json"}')
    (pkg / "custom.json").write_text(
        '\ufeff{"compilerOptions": {"paths": {"shared/*": ["./lib/*"]}}}'
    )
    (tmp_path / "host" / "left.json").write_text(
        '{"extends": "shared-cfg", "compilerOptions": {"paths": {"left/*": ["./left/*"]}}}'
    )
    (tmp_path / "host" / "right.json").write_text('{"extends": "shared-cfg"}')
    (output / "tsconfig.json").write_text('{"extends": ["../left.json", "../right.json"]}')

    (config,) = write_module_tsconfigs([_asset(package)], output)
    data = json.loads(config.read_text())
    assert data["compilerOptions"]["paths"] == {
        "shared/*": [f"{(pkg / 'lib').as_posix()}/*"],
        "#host/*": [f"{output.as_posix()}/*"],
    }
