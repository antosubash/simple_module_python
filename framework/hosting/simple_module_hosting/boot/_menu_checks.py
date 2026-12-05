"""SM037: structural warnings over the static, host-adjusted menu registry."""

from collections import Counter
from urllib.parse import urlsplit

from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_core.web._menu_tree import apply_overrides
from simple_module_core.web.menu import MenuRegistry, MenuSection


def check_menu_structure(registry: MenuRegistry) -> list[Diagnostic]:
    items = apply_overrides(registry, registry.all_items)
    keyed = {item.key: item for item in items if item.key}
    found: list[Diagnostic] = []

    def warn(message: str) -> None:
        found.append(Diagnostic(DiagnosticLevel.WARNING, "SM037", message, "Menus"))

    for key, count in Counter(item.key for item in items if item.key).items():
        if count > 1:
            warn(f"Menu has duplicate key {key!r} ({count} entries)")
    for item in items:
        parent = keyed.get(item.parent) if item.parent else None
        if item.parent and parent is None:
            warn(f"Menu {item.label!r} has missing parent {item.parent!r}")
        elif parent is not None and parent.parent:
            warn(f"Menu {item.label!r} names a child as parent: {item.parent!r}")
        effective = parent if parent is not None and not parent.parent else item
        path = urlsplit(item.url).path
        admin_path = path == "/admin" or path.startswith("/admin/")
        admin_surface = any(
            path == prefix or path.startswith(f"{prefix}/") for prefix in registry._admin_prefixes
        )
        if admin_surface and effective.section != MenuSection.ADMIN_SIDEBAR:
            warn(
                f"Menu {item.label!r} URL {item.url!r} is covered by an AdminSurface "
                "but outside adminSidebar"
            )
        elif not admin_path and effective.section == MenuSection.ADMIN_SIDEBAR:
            warn(f"Menu {item.label!r} in adminSidebar has URL {item.url!r} outside /admin/")
        group = registry.resolve_group(effective)
        if group is not None and group.key.startswith("adhoc:"):
            warn(f"Menu {item.label!r} has unknown group {effective.group!r}")
    return found
