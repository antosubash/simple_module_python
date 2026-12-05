"""Boundary cases shared by static items, providers and host overrides."""

import pytest
from simple_module_core.web.menu import MenuGroup, MenuItem, MenuRegistry, MenuSection


def test_child_inherits_parent_section_and_only_visible_children_survive():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem(
                "Parent", "/admin/p", key="p", group="access", section=MenuSection.ADMIN_SIDEBAR
            ),
            MenuItem("Hidden", "/admin/h", parent="p", permissions=["hidden"]),
            MenuItem("Visible", "/admin/v", parent="p", group="content"),
        ]
    )
    menus = registry.get_for_user(is_authenticated=True)
    assert menus["sidebar"] == []
    assert [row["label"] for row in menus["adminSidebar"][0]["children"]] == ["Visible"]
    assert menus["adminSidebar"][0]["children"][0]["groupKey"] == "access"
    assert [g["key"] for g in registry.visible_groups(menus)["adminSidebar"]] == ["access"]


def test_container_uses_first_visible_child_method_and_order():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/forbidden", key="p", permissions=["admin"], method="post"),
            MenuItem("Late", "/late", parent="p", order=50),
            MenuItem("Denied", "/denied", parent="p", order=-1, permissions=["secret"]),
            MenuItem("First", "/first", parent="p", order=1),
        ]
    )
    row = registry.get_for_user(is_authenticated=True)["sidebar"][0]
    assert (row["url"], row["method"]) == ("/first", "get")
    assert [child["label"] for child in row["children"]] == ["First", "Late"]


def test_parent_with_no_visible_children_and_no_permission_is_absent():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/p", key="p", group="content", permissions=["admin"]),
            MenuItem("Child", "/c", parent="p", permissions=["admin"]),
        ]
    )
    menus = registry.get_for_user(is_authenticated=True)
    assert menus["sidebar"] == []
    assert registry.visible_groups(menus)["sidebar"] == []


@pytest.mark.parametrize("cycle", [False, True])
def test_invalid_parent_cycle_stays_flat(cycle):
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("A", "/a", key="a", parent="b" if cycle else "a"),
            MenuItem("B", "/b", key="b", parent="a"),
        ]
    )
    rows = registry.get_for_user(is_authenticated=True)["sidebar"]
    assert [i["label"] for i in rows] == ["A", "B"]
    assert all(i["children"] == [] for i in rows)


def test_overrides_apply_in_order_and_can_reparent_and_translate():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/p", key="p", group="content"),
            MenuItem("Original", "/c", key="c", label_key="old.label"),
        ]
    )
    registry.override("c", label="Renamed", parent="p", label_key="new.label")
    registry.override(lambda item: item.label == "Renamed", icon="star")
    menus = registry.get_for_user(
        is_authenticated=True, translate=lambda key: {"new.label": "Neu"}.get(key, key)
    )
    child = menus["sidebar"][0]["children"][0]
    assert (child["label"], child["icon"]) == ("Neu", "star")
    assert registry.all_items[1].parent == ""


def test_hidden_override_parent_leaves_child_as_orphan():
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/p", key="p", group="content"),
            MenuItem("Child", "/c", parent="p", group="engagement"),
        ]
    )
    registry.override("p", hidden=True)
    row = registry.get_for_user(is_authenticated=True)["sidebar"][0]
    assert (row["label"], row["groupKey"]) == ("Child", "engagement")


def test_provider_adhoc_group_metadata_is_request_local():
    registry = MenuRegistry()
    early = registry.get_for_user(
        is_authenticated=True, extra_items=[MenuItem("A", "/a", group="Tools", order=1)]
    )
    late = registry.get_for_user(
        is_authenticated=True, extra_items=[MenuItem("B", "/b", group="Tools", order=99)]
    )
    assert registry.visible_groups(early)["sidebar"][0]["order"] == 10001
    assert registry.visible_groups(late)["sidebar"][0]["order"] == 10099


def test_adhoc_order_uses_lowest_static_and_provider_item_order():
    registry = MenuRegistry()
    registry.add(MenuItem("Static", "/s", group="Tools", order=70))
    menus = registry.get_for_user(
        is_authenticated=True,
        extra_items=[
            MenuItem("Provider", "/p", group="Tools", order=2),
            MenuItem("Other", "/o", group="Other", order=50),
        ],
    )
    assert [i["label"] for i in menus["sidebar"]] == ["Provider", "Static", "Other"]
    assert [g["order"] for g in registry.visible_groups(menus)["sidebar"]] == [10002, 10050]
    assert registry.resolve_group(registry.all_items[0]).order == 10070


def test_custom_groups_are_section_local_and_legacy_labels_resolve():
    registry = MenuRegistry()
    registry.add_group(MenuGroup("tools", "Tools", "custom.tools", order=1, icon="wrench"))
    registry.add_group(
        MenuGroup("tools", "Admin Tools", order=1, section=MenuSection.ADMIN_SIDEBAR)
    )
    registry.add(MenuItem("Tool", "/tool", group="TOOLS"))
    menus = registry.get_for_user(
        is_authenticated=True, translate=lambda key: {"custom.tools": "Werkzeuge"}.get(key, key)
    )
    assert menus["sidebar"][0]["groupKey"] == "tools"
    assert registry.visible_groups(menus)["sidebar"] == [
        {
            "key": "tools",
            "label": "Tools",
            "icon": "wrench",
            "order": 1,
        }
    ]
