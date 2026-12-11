"""Request-local menu grouping and one-level, permission-safe nesting."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .menu import MenuGroup, MenuItem, MenuRegistry, MenuSection


class _MenuPayload(dict[str, list[dict]]):
    # Keep provider group metadata request-local without adding wire fields.
    def __init__(self) -> None:
        super().__init__()
        self.groups: dict[tuple[str, str], MenuGroup] = {}


def _render(key: str, fallback: str, translate: Callable[[str], str] | None) -> str:
    if not key or translate is None:
        return fallback
    translated = translate(key)
    return fallback if translated == key else translated


def build_menu_tree(
    registry: MenuRegistry,
    items: list[MenuItem],
    visible: Callable[[MenuItem], bool],
    translate: Callable[[str], str] | None,
) -> dict[str, list[dict]]:
    from .menu import MenuSection

    result = _MenuPayload()
    result.update({section.value: [] for section in MenuSection})
    parents = {item.key: item for item in items if item.key and not item.parent}
    children: dict[int, list[MenuItem]] = {}
    roots: list[MenuItem] = []
    for item in items:
        if item.parent and item.parent in parents:
            if visible(item):
                children.setdefault(id(parents[item.parent]), []).append(item)
        else:
            roots.append(item)

    roots = [item for item in roots if visible(item) or id(item) in children]

    # An ad-hoc group sorts by its lowest *visible* root order, so it is
    # request-local; collect those minima in one pass (#1400).
    adhoc_min: dict[tuple, int] = {}
    for root in roots:
        identity = (root.section, root.group)
        if identity not in adhoc_min or root.order < adhoc_min[identity]:
            adhoc_min[identity] = root.order
    resolved: dict[tuple, MenuGroup | None] = {}

    def group_for(item: MenuItem) -> MenuGroup | None:
        # Resolution depends only on these fields; group_key labels ad-hoc groups.
        identity = (item.section, item.group, item.group_key)
        if identity not in resolved:
            group = registry.resolve_group(item)
            if group is not None and group.key.startswith("adhoc:"):
                group = replace(group, order=10_000 + adhoc_min[(item.section, item.group)])
            resolved[identity] = group
        return resolved[identity]

    def sort_key(item: MenuItem) -> tuple:
        group = group_for(item)
        return (
            0 if group is None else 2 if group.key.startswith("adhoc:") else 1,
            group.order if group else 0,
            item.order,
            item.label,
        )

    def payload(item: MenuItem, group: MenuGroup | None) -> dict:
        row: dict = {
            "label": _render(item.label_key, item.label, translate),
            "url": item.url,
            "icon": item.icon,
            "method": item.method,
            "key": item.key,
            "group": _render(group.label_key, group.label, translate) if group else "",
            "groupKey": group.key if group else "",
            "children": [],
        }
        if item.badge_prop:
            row["badgeProp"] = item.badge_prop
        return row

    for item in sorted(roots, key=sort_key):
        descendants = sorted(children.get(id(item), []), key=lambda i: (i.order, i.label))
        allowed = visible(item)
        group = group_for(item)
        row = payload(item, group)
        row["children"] = [payload(child, group) for child in descendants]
        if not allowed:
            row["url"] = descendants[0].url
            row["method"] = descendants[0].method
        section = (item.section or MenuSection.SIDEBAR).value
        result[section].append(row)
        if group:
            result.groups[(section, group.key)] = group
    return result


def visible_groups(
    registry: MenuRegistry,
    menus: dict[str, list[dict]],
    translate: Callable[[str], str] | None,
) -> dict[str, list[dict]]:
    from .menu import MenuGroup, MenuSection

    result: dict[str, list[dict]] = {section.value: [] for section in MenuSection}
    for section, rows in menus.items():
        seen: set[str] = set()
        for row in rows:
            key = row.get("groupKey", "")
            if not key or key in seen:
                continue
            seen.add(key)
            group = registry._groups.get((MenuSection(section), key))
            if group is None:
                group = getattr(menus, "groups", {}).get((section, key))
            if group is None:
                group = MenuGroup(key, row.get("group", ""), order=10_000 + len(seen))
            result[section].append(
                {
                    "key": key,
                    "label": _render(group.label_key, group.label, translate),
                    "icon": group.icon,
                    "order": group.order,
                }
            )
    return result


def apply_overrides(
    registry: MenuRegistry, items: list[MenuItem], *, warn: bool = False
) -> list[MenuItem]:
    keys = {item.key for item in items if item.key}
    for index, (target, hidden, changes) in enumerate(registry._overrides):
        if (
            warn
            and isinstance(target, str)
            and target not in keys
            and index not in registry._warned_overrides
        ):
            registry._warned_overrides.add(index)
            logging.getLogger("simple_module_core.web.menu").warning(
                "Menu override target %r matched no items", target
            )
        updated = []
        for item in items:
            matches = item.key == target if isinstance(target, str) else target(item)
            if not matches:
                updated.append(item)
            elif not hidden:
                updated.append(replace(item, **changes))
        items = updated
    return items


def sorted_groups(registry: MenuRegistry, section: MenuSection) -> list[MenuGroup]:
    """A section's groups by order, cached until a group is added or overridden (#1400)."""
    # Keep in-flight reads on their generation when a group mutation invalidates it.
    cache = registry._sorted_groups
    if section not in cache:
        members = (g for g in registry._groups.values() if g.section == section)
        cache[section] = sorted(members, key=lambda g: g.order)
    return list(cache[section])


def resolve_group(registry: MenuRegistry, item: MenuItem) -> MenuGroup | None:
    from .menu import MenuGroup, MenuSection

    if not item.group:
        return None
    section = item.section or MenuSection.SIDEBAR
    if group := registry._groups.get((section, item.group)):
        return group
    for group in registry.groups(section):
        if item.group.casefold() in (group.key.casefold(), group.label.casefold()):
            return group
    order = min(
        (i.order for i in registry._items if i.section == section and i.group == item.group),
        default=item.order,
    )
    return MenuGroup(f"adhoc:{item.group}", item.group, item.group_key, 10_000 + order, section)
