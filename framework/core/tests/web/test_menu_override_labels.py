"""Host label overrides must take precedence over a module's original catalog keys."""

import pytest
from simple_module_core.web.menu import MenuItem, MenuRegistry


@pytest.mark.parametrize("predicate", [False, True])
@pytest.mark.parametrize("provider", [False, True])
def test_literal_label_override_replaces_original_translation(predicate, provider):
    registry = MenuRegistry()
    item = MenuItem("Files", "/files", key="files", label_key="files.label")
    if not provider:
        registry.add(item)
    registry.override(
        (lambda entry: entry.url == "/files") if predicate else "files", label="Media"
    )

    menus = registry.get_for_user(
        is_authenticated=True,
        extra_items=[item] if provider else [],
        translate=lambda key: {"files.label": "Dateien"}.get(key, key),
    )
    assert menus["sidebar"][0]["label"] == "Media"


@pytest.mark.parametrize(
    "label_key, expected", [(None, "Marketing"), ("host.marketing", "Werbung")]
)
def test_group_label_override_replaces_original_translation(label_key, expected):
    registry = MenuRegistry()
    registry.add(MenuItem("Campaigns", "/campaigns", group="engagement"))
    registry.override_group("engagement", label="Marketing", label_key=label_key)

    def translate(key):
        return {"ui.nav_groups.engagement": "Engagement", "host.marketing": "Werbung"}.get(key, key)

    menus = registry.get_for_user(is_authenticated=True, translate=translate)
    assert menus["sidebar"][0]["group"] == expected
    assert registry.visible_groups(menus, translate)["sidebar"][0]["label"] == expected


def test_regrouping_drops_the_old_adhoc_group_translation():
    registry = MenuRegistry()
    registry.add(MenuItem("Files", "/files", key="files", group="content", group_key="old.content"))
    registry.override("files", group="Media")

    def translate(key):
        return {"old.content": "Inhalt"}.get(key, key)

    menus = registry.get_for_user(is_authenticated=True, translate=translate)
    assert menus["sidebar"][0]["group"] == "Media"
    assert registry.visible_groups(menus, translate)["sidebar"][0]["label"] == "Media"
