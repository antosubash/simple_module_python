"""Menu system — modules contribute menu items, filtered by user roles."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from starlette.requests import Request

    from simple_module_core.web.admin_surface import AdminSurface

logger = logging.getLogger(__name__)

MenuItemMethod = Literal["get", "post"]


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


@dataclass(frozen=True)
class MenuItem:
    """A single navigation entry."""

    label: str
    url: str
    label_key: str = ""
    """Catalog key for ``label``. Empty = ship ``label`` verbatim.

    Menu labels are rendered on every page, so they are translated on the
    server — the payload carries finished text and every render site (sidebar,
    topbar, command palette) keeps working untouched. A key that resolves to
    nothing falls back to ``label``, so a missing translation degrades to
    English rather than to a raw dotted key on screen.
    """
    icon: str = ""
    order: int = 0
    section: MenuSection | None = None
    requires_auth: bool = True
    roles: list[str] = field(default_factory=list)
    """Empty list = visible to all authenticated users."""
    permissions: list[str] = field(default_factory=list)
    """Permission keys required to see this entry. Empty = no permission check.

    Declare the same permission the target route enforces. Roles alone cannot
    express this: a custom role holding ``settings.view`` should see Settings,
    and hard-coding ``roles=["admin"]`` would hide it from them while still
    showing it to any admin-adjacent role that cannot actually open it. An
    entry that 403s on click is worse than no entry at all. All listed
    permissions must be held, matching how route guards compose.
    """
    method: MenuItemMethod = "get"
    """HTTP method used when the item is activated. ``"post"`` renders as an
    Inertia form submission so the target endpoint can be POST-only (e.g. logout)."""
    group_key: str = ""
    """Catalog key for an ad-hoc ``group`` label (registered groups carry their
    own ``label_key``), with the same fallback rule as ``label_key``."""
    group: str = ""
    """A registered group key (``"content"``, ``"system"``, …). Empty = ungrouped:
    rendered first, without a header.

    A string that is not a registered key is matched case-insensitively against
    registered keys and English labels, so a legacy ``"System"`` lands in the
    canonical group instead of opening a second header. Anything else becomes an
    ad-hoc group after the registered ones, and ``SM037`` warns. ``order`` sorts
    within the group; the group's own order places the group."""
    key: str = ""
    """Stable id (``<module>.<entry>``): a ``parent`` target and an ``override``
    target. Empty = neither."""
    parent: str = ""
    """``key`` of the item this one nests under (one level). The child takes the
    parent's section and group. A missing parent renders the child top-level."""

    _default_section: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_default_section", self.section is None)
        if self.section is None:
            object.__setattr__(self, "section", MenuSection.SIDEBAR)


MenuProvider = Callable[["Request"], "Awaitable[Iterable[MenuItem]] | Iterable[MenuItem]"]
"""Per-request source of menu items; sync or async."""


class MenuRegistry:
    """Collects menu items from all modules and filters them per-request."""

    def __init__(self) -> None:
        self._groups = {(g.section, g.key): g for g in CANONICAL_GROUPS}
        self._overrides: list[tuple[str | Callable[[MenuItem], bool], bool, dict]] = []
        self._warned_overrides: set[int] = set()
        self._items: list[MenuItem] = []
        self._admin_surface: AdminSurface | None = None
        self._admin_prefixes: set[str] = set()
        self._sorted: list[MenuItem] | None = None
        self._providers: list[MenuProvider] = []
        self._failed_providers: set[int] = set()

    def add_group(self, group: MenuGroup) -> None:
        identity = (group.section, group.key)
        if identity in self._groups:
            raise ValueError(f"Duplicate menu group {group.key!r} in {group.section}")
        self._groups[identity] = group

    def override_group(
        self,
        key: str,
        *,
        section: MenuSection = MenuSection.SIDEBAR,
        label: str | None = None,
        label_key: str | None = None,
        order: int | None = None,
        icon: str | None = None,
    ) -> None:
        identity = (section, key)
        changes = {
            k: v
            for k, v in locals().items()
            if k in {"label", "label_key", "order", "icon"} and v is not None
        }
        self._groups[identity] = replace(self._groups[identity], **changes)

    def groups(self, section: MenuSection) -> list[MenuGroup]:
        return sorted(
            (g for g in self._groups.values() if g.section == section), key=lambda g: g.order
        )

    def resolve_group(self, item: MenuItem) -> MenuGroup | None:
        from ._menu_tree import resolve_group

        return resolve_group(self, item)

    def override(
        self,
        target: str | Callable[[MenuItem], bool],
        *,
        hidden: bool = False,
        group: str | None = None,
        order: int | None = None,
        label: str | None = None,
        label_key: str | None = None,
        parent: str | None = None,
        section: MenuSection | None = None,
        icon: str | None = None,
    ) -> None:
        changes = {
            k: v
            for k, v in locals().items()
            if k not in {"self", "target", "hidden"} and v is not None
        }
        self._overrides.append((target, hidden, changes))

    def _apply_overrides(self, items: list[MenuItem], *, warn: bool = False) -> list[MenuItem]:
        from ._menu_tree import apply_overrides

        return apply_overrides(self, items, warn=warn)

    def visible_groups(
        self,
        menus: dict[str, list[dict]],
        translate: Callable[[str], str] | None = None,
    ) -> dict[str, list[dict]]:
        from ._menu_tree import visible_groups

        return visible_groups(self, menus, translate)

    @contextmanager
    def admin_surface(self, surface: AdminSurface | None):
        """Scope admin menu defaults to one module's registration hook."""
        previous = self._admin_surface
        if surface is not None:
            self._admin_prefixes.add(surface.prefix)
        self._admin_surface = surface
        try:
            yield
        finally:
            self._admin_surface = previous

    def add(self, item: MenuItem) -> None:
        self._items.append(self._admin_surface.menu_defaults(item) if self._admin_surface else item)
        self._sorted = None

    def add_many(self, items: list[MenuItem]) -> None:
        self._items.extend(
            [self._admin_surface.menu_defaults(i) for i in items] if self._admin_surface else items
        )
        self._sorted = None

    def remove(self, predicate: Callable[[MenuItem], bool]) -> int:
        """Drop static items for which *predicate* is true; return how many."""
        kept = [i for i in self._items if not predicate(i)]
        removed = len(self._items) - len(kept)
        self._items = kept
        self._sorted = None
        return removed

    def add_provider(self, provider: MenuProvider) -> None:
        """Register a per-request provider of extra menu items.

        Evaluated inside ``InertiaLayoutDataMiddleware`` (auth and
        ``request.state.tenant_id`` already resolved) and then overridden,
        filtered, translated, grouped and nested like static items. A provider
        that raises is logged and contributes nothing.
        """
        if surface := self._admin_surface:
            original = provider

            async def provider(request):
                result = original(request)
                if inspect.isawaitable(result):
                    result = await result
                return [surface.menu_defaults(item) for item in result]

        self._providers.append(provider)

    async def collect_provider_items(self, request: Request) -> list[MenuItem]:
        items: list[MenuItem] = []
        for provider in self._providers:
            try:
                result = provider(request)
                if inspect.isawaitable(result):
                    result = await result
                # Materialise first: a generator failing midway must add nothing.
                items.extend(list(result))
            except Exception:
                if id(provider) not in self._failed_providers:
                    self._failed_providers.add(id(provider))
                    logger.warning(
                        "Menu provider %r failed; contributing nothing", provider, exc_info=True
                    )
        return items

    @property
    def all_items(self) -> list[MenuItem]:
        if self._sorted is None:
            self._sorted = sorted(self._items, key=lambda i: i.order)
        return self._sorted

    async def get_for_request(
        self,
        request: Request,
        *,
        is_authenticated: bool,
        roles: list[str] | None = None,
        permissions: list[str] | None = None,
        translate: Callable[[str], str] | None = None,
    ) -> dict[str, list[dict]]:
        """:meth:`get_for_user` over static items plus this request's provider items."""
        extra = await self.collect_provider_items(request) if self._providers else []
        return self.get_for_user(
            is_authenticated=is_authenticated,
            roles=roles,
            permissions=permissions,
            translate=translate,
            extra_items=extra,
        )

    def get_for_user(
        self,
        *,
        is_authenticated: bool,
        roles: list[str] | None = None,
        permissions: list[str] | None = None,
        translate: Callable[[str], str] | None = None,
        extra_items: Iterable[MenuItem] = (),
    ) -> dict[str, list[dict]]:
        """Return menu items by section: overridden, filtered, grouped and nested.

        ``permissions`` is the caller's already-expanded permission list (no
        wildcards). Items declaring permissions the caller lacks are dropped,
        so the sidebar never offers a screen that will 403 on click. A parent
        the caller cannot open but whose child they can stays as a container
        pointing at its first visible child.

        ``translate`` resolves label/group keys against the request's locale;
        omitting it ships the literal labels.
        """
        from ._menu_tree import build_menu_tree

        items = self._apply_overrides([*self.all_items, *extra_items], warn=True)
        granted = set(permissions or [])

        def visible(item: MenuItem) -> bool:
            return (
                (not item.requires_auth or is_authenticated)
                and (not item.roles or bool(set(roles or []).intersection(item.roles)))
                and granted.issuperset(item.permissions)
            )

        return build_menu_tree(self, items, visible, translate)
