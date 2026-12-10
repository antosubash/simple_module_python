"""Menu rendering resolves each group once per render and caches sorted groups (#1400)."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from simple_module_core.web import _menu_tree
from simple_module_core.web.menu import MenuGroup, MenuItem, MenuRegistry, MenuSection


def test_sorted_groups_refresh_after_add_group():
    registry = MenuRegistry()
    before = [g.key for g in registry.groups(MenuSection.SIDEBAR)]
    registry.add_group(MenuGroup("early", "Early", order=1))
    after = [g.key for g in registry.groups(MenuSection.SIDEBAR)]
    assert after == ["early", *before]


def test_sorted_groups_refresh_after_override_group():
    registry = MenuRegistry()
    registry.groups(MenuSection.SIDEBAR)
    registry.override_group("organisation", order=1)
    assert registry.groups(MenuSection.SIDEBAR)[0].key == "organisation"


def test_groups_returns_a_copy():
    registry = MenuRegistry()
    registry.groups(MenuSection.SIDEBAR).clear()
    assert registry.groups(MenuSection.SIDEBAR)


@pytest.mark.parametrize("mutation", ["add", "override"])
def test_group_invalidation_during_sort_does_not_publish_stale_groups(monkeypatch, mutation):
    registry = MenuRegistry()
    sorted_old_groups, resume = Event(), Event()

    def paused_sort(*args, **kwargs):
        groups = sorted(*args, **kwargs)
        sorted_old_groups.set()
        assert resume.wait(timeout=5)
        return groups

    monkeypatch.setattr(_menu_tree, "sorted", paused_sort, raising=False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(registry.groups, MenuSection.SIDEBAR)
        try:
            assert sorted_old_groups.wait(timeout=5)
            if mutation == "add":
                registry.add_group(MenuGroup("early", "Updated", order=1))
            else:
                registry.override_group("organisation", label="Updated", order=1)
        finally:
            resume.set()
        pending.result(timeout=5)

    assert registry.groups(MenuSection.SIDEBAR)[0].label == "Updated"


def test_each_group_is_resolved_once_per_render(monkeypatch):
    registry = MenuRegistry()
    for i in range(30):
        group = ["content", "engagement", "Adhoc A", "Adhoc B", ""][i % 5]
        registry.add(MenuItem(label=f"Item {i}", url=f"/x/{i}/", group=group, order=i))
    calls = []
    original = MenuRegistry.resolve_group

    def counting(self, item):
        calls.append(item.group)
        return original(self, item)

    monkeypatch.setattr(MenuRegistry, "resolve_group", counting)
    registry.get_for_user(is_authenticated=True)
    assert sorted(calls) == sorted(["content", "engagement", "Adhoc A", "Adhoc B", ""])


def test_adhoc_groups_with_distinct_label_keys_keep_their_own_label():
    registry = MenuRegistry()
    registry.add(MenuItem(label="One", url="/one/", group="Tools", group_key="a.tools", order=1))
    registry.add(MenuItem(label="Two", url="/two/", group="Tools", group_key="b.tools", order=2))
    rows = registry.get_for_user(
        is_authenticated=True, translate={"a.tools": "Outils A", "b.tools": "Outils B"}.get
    )[MenuSection.SIDEBAR.value]
    assert [r["group"] for r in rows] == ["Outils A", "Outils B"]
