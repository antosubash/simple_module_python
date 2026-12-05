"""Menu sections and registered groups (re-exported by ``simple_module_core.web.menu``)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class MenuSection(StrEnum):
    """Where the menu item appears in the UI."""

    SIDEBAR = "sidebar"
    ADMIN_SIDEBAR = "adminSidebar"
    NAVBAR = "navbar"
    USER_DROPDOWN = "userDropdown"


@dataclass(frozen=True)
class MenuGroup:
    """A section-local group with its own order and translated heading."""

    key: str
    label: str
    label_key: str = ""
    order: int = 0
    section: MenuSection = MenuSection.SIDEBAR
    icon: str = ""


CANONICAL_GROUPS: tuple[MenuGroup, ...] = tuple(
    MenuGroup(key, label, f"ui.nav_groups.{key}", order, section)
    for key, label, order, section in (
        ("content", "Content", 200, MenuSection.SIDEBAR),
        ("engagement", "Engagement", 300, MenuSection.SIDEBAR),
        ("organisation", "Organisation", 400, MenuSection.SIDEBAR),
        ("access", "Access", 100, MenuSection.ADMIN_SIDEBAR),
        ("appearance", "Appearance", 200, MenuSection.ADMIN_SIDEBAR),
        ("data", "Data", 300, MenuSection.ADMIN_SIDEBAR),
        ("system", "System", 900, MenuSection.ADMIN_SIDEBAR),
    )
)
