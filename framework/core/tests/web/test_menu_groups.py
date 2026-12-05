"""Registered groups, host overrides and a permission-safe one-level menu tree."""

import logging

import pytest
from simple_module_core.web.admin_surface import AdminSurface
from simple_module_core.web.menu import MenuGroup, MenuItem, MenuRegistry, MenuSection
from starlette.requests import Request


def menus(registry, **kwargs):
    return registry.get_for_user(is_authenticated=True, **kwargs)


def test_canonical_groups_registered():
    registry = MenuRegistry()
    assert [g.key for g in registry.groups(MenuSection.ADMIN_SIDEBAR)] == [
        "access",
        "appearance",
        "data",
        "system",
    ]
    assert [g.key for g in registry.groups(MenuSection.SIDEBAR)] == [
        "content",
        "engagement",
        "organisation",
    ]


@pytest.mark.parametrize("group", ["System", "SYSTEM", "system"])
def test_legacy_label_resolves_to_canonical(group):
    registry = MenuRegistry()
    registry.add(MenuItem("Tasks", "/admin/tasks", group=group, section=MenuSection.ADMIN_SIDEBAR))
    registry.add(
        MenuItem("Settings", "/admin/settings", group="system", section=MenuSection.ADMIN_SIDEBAR)
    )
    payload = menus(registry)
    assert {i["groupKey"] for i in payload["adminSidebar"]} == {"system"}
    assert registry.visible_groups(payload)["adminSidebar"] == [
        {"key": "system", "label": "System", "icon": "", "order": 900}
    ]


def test_order_is_group_local():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Engage", "/e", group="engagement", order=1),
            MenuItem("Content", "/c", group="content", order=999),
        ]
    )
    assert [i["label"] for i in menus(registry)["sidebar"]] == ["Content", "Engage"]


def test_ungrouped_first():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Access", "/admin/a", group="access", section=MenuSection.ADMIN_SIDEBAR),
            MenuItem("Home", "/admin/home", order=500, section=MenuSection.ADMIN_SIDEBAR),
        ]
    )
    assert [i["label"] for i in menus(registry)["adminSidebar"]] == ["Home", "Access"]


def test_adhoc_group_after_registered():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Widget", "/w", group="Widgets", order=1, section=MenuSection.ADMIN_SIDEBAR),
            MenuItem(
                "System", "/admin/s", group="system", order=999, section=MenuSection.ADMIN_SIDEBAR
            ),
        ]
    )
    payload = menus(registry)
    assert [i["label"] for i in payload["adminSidebar"]] == ["System", "Widget"]
    assert registry.visible_groups(payload)["adminSidebar"][-1] == {
        "key": "adhoc:Widgets",
        "label": "Widgets",
        "icon": "",
        "order": 10001,
    }


def test_children_nested_under_parent():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Campaigns", "/c", key="nl.campaigns", group="engagement"),
            MenuItem("Import", "/i", key="nl.import", parent="nl.campaigns", group="content"),
        ]
    )
    sidebar = menus(registry)["sidebar"]
    assert len(sidebar) == 1
    assert sidebar[0]["key"] == "nl.campaigns"
    assert sidebar[0]["children"] == [
        {
            "label": "Import",
            "url": "/i",
            "icon": "",
            "method": "get",
            "key": "nl.import",
            "group": "Engagement",
            "groupKey": "engagement",
            "children": [],
        }
    ]


@pytest.mark.parametrize(
    "gate", [{"permissions": ["x"]}, {"roles": ["admin"]}, {"requires_auth": True}]
)
def test_parent_hidden_but_child_visible_becomes_container(gate):
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/forbidden", key="parent", group="content", **gate),
            MenuItem("Child", "/child", parent="parent", requires_auth=False),
        ]
    )
    payload = registry.get_for_user(is_authenticated=False)["sidebar"]
    assert payload[0]["url"] == "/child"
    assert payload[0]["children"][0]["url"] == "/child"


def test_missing_parent_renders_top_level():
    registry = MenuRegistry()
    registry.add(MenuItem("Orphan", "/o", parent="absent", group="content"))
    assert menus(registry)["sidebar"][0]["label"] == "Orphan"


def test_grandchild_treated_as_top_level():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/p", key="p"),
            MenuItem("Child", "/c", key="c", parent="p"),
            MenuItem("Grandchild", "/g", parent="c"),
        ]
    )
    payload = menus(registry)["sidebar"]
    assert [i["label"] for i in payload] == ["Grandchild", "Parent"]
    assert payload[1]["children"][0]["label"] == "Child"


@pytest.mark.parametrize("provider_parent", [False, True])
async def test_provider_child_nests_under_static_parent(provider_parent):
    registry = MenuRegistry()
    parent = MenuItem("Parent", "/p", key="p", group="content")
    child = MenuItem("Child", "/c", parent="p")
    registry.add(child if provider_parent else parent)
    registry.add_provider(lambda request: [parent if provider_parent else child])
    payload = await registry.get_for_request(Request({"type": "http"}), is_authenticated=True)
    assert len(payload["sidebar"]) == 1
    assert payload["sidebar"][0]["children"][0]["label"] == "Child"


def test_override_hidden():
    registry = MenuRegistry()
    registry.add(MenuItem("Hidden", "/h", key="h"))
    registry.override("h", hidden=True)
    assert menus(registry)["sidebar"] == []


def test_override_moves_group_and_order():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Moved", "/m", key="m", group="content"),
            MenuItem("Other", "/o", group="system", section=MenuSection.ADMIN_SIDEBAR),
        ]
    )
    registry.override("m", group="system", order=-1, section=MenuSection.ADMIN_SIDEBAR, icon="star")
    payload = menus(registry)
    assert payload["sidebar"] == []
    assert [i["label"] for i in payload["adminSidebar"]] == ["Moved", "Other"]
    assert payload["adminSidebar"][0]["icon"] == "star"
    assert registry.all_items[0].group == "content"


def test_override_predicate():
    registry = MenuRegistry()
    registry.add(MenuItem("Old", "/old", key="old"))
    registry.override(lambda item: item.url == "/old", label="New")
    assert menus(registry)["sidebar"][0]["label"] == "New"


async def test_override_applies_to_provider_items():
    registry = MenuRegistry()
    registry.add_provider(lambda request: [MenuItem("Old", "/p", key="dynamic")])
    registry.override("dynamic", label="New")
    payload = await registry.get_for_request(Request({"type": "http"}), is_authenticated=True)
    assert payload["sidebar"][0]["label"] == "New"


def test_override_unknown_key_warns_once(caplog):
    registry = MenuRegistry()
    registry.override("unknown", hidden=True)
    with caplog.at_level(logging.WARNING):
        menus(registry)
        menus(registry)
    assert len([r for r in caplog.records if "unknown" in r.message]) == 1


def test_add_group_duplicate_raises():
    registry = MenuRegistry()
    with pytest.raises(ValueError):
        registry.add_group(MenuGroup("content", "Duplicate"))


def test_override_group_reorders():
    registry = MenuRegistry()
    registry.override_group("engagement", order=1, label="Community", icon="users")
    assert registry.groups(MenuSection.SIDEBAR)[0].key == "engagement"
    registry.add(MenuItem("Chat", "/chat", group="engagement"))
    assert registry.visible_groups(menus(registry))["sidebar"][0]["icon"] == "users"
    with pytest.raises(KeyError):
        registry.override_group("unknown", label="Unknown")


def test_admin_surface_group_resolves():
    registry = MenuRegistry()
    with registry.admin_surface(AdminSurface(prefix="/admin/x", menu_group="Access")):
        registry.add(MenuItem("X", "/admin/x/"))
    assert menus(registry)["adminSidebar"][0]["groupKey"] == "access"


def test_registered_group_translation_uses_group_catalog():
    registry = MenuRegistry()
    registry.add(MenuItem("Files", "/files", group="Content", group_key="old.content"))

    def translate(key):
        return {"ui.nav_groups.content": "Inhalt"}.get(key, key)

    payload = menus(registry, translate=translate)
    assert payload["sidebar"][0]["group"] == "Inhalt"
    assert registry.visible_groups(payload, translate)["sidebar"][0]["label"] == "Inhalt"
