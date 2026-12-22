"""``NAV_ICON_NAMES`` is the Python mirror of NavIcon.tsx's ``ICON_MAP`` (SM044)."""

import re
from pathlib import Path

from simple_module_core.web.nav_icons import NAV_ICON_NAMES

_NAV_ICON = Path(__file__).parents[4] / "packages/ui/src/components/NavIcon.tsx"


def test_python_icon_names_match_the_navicon_component():
    body = (
        _NAV_ICON.read_text(encoding="utf-8").split("ICON_MAP = {", 1)[1].split("} as const", 1)[0]
    )
    declared = {a or b for a, b in re.findall(r"^\s+(?:'([\w-]+)'|(\w+)):", body, re.M)}

    assert declared, "could not read ICON_MAP"
    assert declared == NAV_ICON_NAMES, (
        "Update framework/core/simple_module_core/web/nav_icons.py to match NavIcon.tsx: "
        f"missing {sorted(declared - NAV_ICON_NAMES)}, extra {sorted(NAV_ICON_NAMES - declared)}"
    )


def test_menus_doc_lists_every_icon_name():
    menus = (_NAV_ICON.parents[4] / "docs/framework/menus.md").read_text(encoding="utf-8")

    assert [n for n in sorted(NAV_ICON_NAMES) if f"`{n}`" not in menus] == []
