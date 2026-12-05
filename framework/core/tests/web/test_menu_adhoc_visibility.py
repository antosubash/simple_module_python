"""Ad-hoc group positions depend on the entries actually rendered in that group."""

import pytest
from simple_module_core.web.menu import MenuItem, MenuRegistry


@pytest.mark.parametrize("nested", [False, True])
def test_ignored_entries_do_not_set_an_adhoc_groups_order(nested):
    registry = MenuRegistry()
    registry.add_many(
        [
            MenuItem("Parent", "/parent", key="parent", group="content"),
            MenuItem("Other", "/other", group="Other", order=50),
            MenuItem("Tool", "/tool", group="Tools", order=100),
            MenuItem(
                "Ignored group order",
                "/ignored",
                group="Tools",
                order=0,
                parent="parent" if nested else "",
                permissions=[] if nested else ["secret"],
            ),
        ]
    )

    menus = registry.get_for_user(is_authenticated=True)
    assert [row["label"] for row in menus["sidebar"]] == ["Parent", "Other", "Tool"]
    assert [
        (group["key"], group["order"]) for group in registry.visible_groups(menus)["sidebar"]
    ] == [
        ("content", 200),
        ("adhoc:Other", 10050),
        ("adhoc:Tools", 10100),
    ]
