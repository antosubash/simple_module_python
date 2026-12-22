"""SM043 and SM044: menu entries that silently never show or never draw an icon."""

from __future__ import annotations

import difflib
import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_core.web._menu_tree import apply_overrides
from simple_module_core.web.menu import MenuRegistry, MenuSection
from simple_module_core.web.nav_icons import NAV_ICON_NAMES

NAVBAR_AUTH_CODE = "SM043"
UNKNOWN_ICON_CODE = "SM044"
_REGISTER_ICON = re.compile(r"""registerIcon\(\s*['"]([^'"]+)['"]""")
_SKIP_DIRS = frozenset({"node_modules", ".venv", "dist", "__pycache__", ".git"})


def _registered_icon_names(roots: Iterable[Path]) -> set[str]:
    """Icon names passed to ``registerIcon('…')`` in any ts/tsx file under *roots*."""
    names: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        # Prune while walking: ``rglob`` would still descend into ``node_modules``.
        # Only parts below *root* count: an installed module's own root sits inside ``.venv``.
        for current, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            for file in files:
                if not file.endswith((".ts", ".tsx")):
                    continue
                try:
                    text = (Path(current) / file).read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                names.update(_REGISTER_ICON.findall(text))
    return names


def module_source_roots(modules: Iterable[object], project_root: Path) -> list[Path]:
    """Where an app or module could call ``registerIcon``: its host client app and packages."""
    # A flat host keeps its client app at the project root.
    roots = [project_root / "host" / "client_app", project_root / "client_app"]
    for mod in modules:
        package = type(mod).__module__.split(".", 1)[0]
        init = getattr(sys.modules.get(package), "__file__", None)
        if init:
            roots.append(Path(init).parent)
    return roots


def check_menu_entries(
    registry: MenuRegistry, source_roots: Iterable[Path] = ()
) -> list[Diagnostic]:
    items = apply_overrides(registry, registry.all_items)
    found: list[Diagnostic] = []
    unknown: dict[str, list[str]] = {}
    for item in items:
        if (
            item.section == MenuSection.NAVBAR
            and item.requires_auth
            and not item.permissions
            and not item.roles
        ):
            found.append(
                Diagnostic(
                    level=DiagnosticLevel.WARNING,
                    code=NAVBAR_AUTH_CODE,
                    message=(
                        f"Navbar entry {item.label!r} ({item.url}) has requires_auth=True, "
                        "so it never shows to anonymous visitors of the public site"
                    ),
                    module_name="Menus",
                    suggestion=(
                        "Pass requires_auth=False for a public link; keep True and add "
                        "permissions=[...] if it is meant for signed-in users only"
                    ),
                )
            )
        icon = item.icon
        if icon and "." not in icon and icon not in NAV_ICON_NAMES:
            unknown.setdefault(icon, []).append(item.label)
    if unknown:
        # Only read the sources when something looks wrong: it is the slow part.
        registered = _registered_icon_names(source_roots)
        for icon, labels in sorted(unknown.items()):
            if icon in registered:
                continue
            close = difflib.get_close_matches(icon, sorted(NAV_ICON_NAMES), n=1, cutoff=0.6)
            hint = f" (did you mean {close[0]!r}?)" if close else ""
            found.append(
                Diagnostic(
                    level=DiagnosticLevel.WARNING,
                    code=UNKNOWN_ICON_CODE,
                    message=(
                        f"Menu entry {', '.join(map(repr, labels))} uses icon {icon!r}, which "
                        f"the navigation cannot draw{hint}; it renders without an icon"
                    ),
                    module_name="Menus",
                    suggestion=(
                        "Use a built-in icon name (listed under Icons in the Menus docs), or call "
                        f"registerIcon({icon!r}, Component) in the app's client code"
                    ),
                )
            )
    return found
