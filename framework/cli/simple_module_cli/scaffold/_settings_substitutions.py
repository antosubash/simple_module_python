"""Placeholders filled when ``create_module(with_settings=True)`` is used."""

from __future__ import annotations

from pathlib import Path


def settings_substitutions(module_root: Path, *, with_settings: bool) -> dict[str, str]:
    """Settings placeholders for the module template; blank without settings."""
    if not with_settings:
        return dict.fromkeys(
            ("{{SETTINGS_HOOK}}", "{{SETTINGS_FASTAPI_IMPORT}}", "{{SETTINGS_IMPORT}}"), ""
        )
    hook = module_root / "_optional" / "settings-hook.py.tpl"
    return {
        "{{SETTINGS_HOOK}}": hook.read_text(encoding="utf-8"),
        "{{SETTINGS_FASTAPI_IMPORT}}": "from fastapi import FastAPI\n",
        "{{SETTINGS_IMPORT}}": (
            "from simple_module_core.settings.module_settings import register_module_settings\n"
        ),
    }
