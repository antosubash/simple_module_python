"""E2E coverage for menu groups: collapsible headers and one-level nesting.

* collapsing a group hides its items and survives a reload (localStorage);
* the group holding the current page is always open, whatever was stored;
* a nested child (Background tasks > Logs) wins the active highlight on its
  own page, by longest URL prefix, instead of its parent.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


@pytest.fixture
def admin_page(authenticated_page: Page) -> Iterator[Page]:
    page = authenticated_page
    page.goto("/admin/users/")
    yield page
    page.evaluate("() => localStorage.removeItem('sm.nav.collapsed.adminSidebar')")


def _nav(page: Page):
    return page.get_by_role("complementary").get_by_role("navigation")


def test_collapsed_group_persists_and_reopens_for_current_page(admin_page: Page) -> None:
    page = admin_page
    nav = _nav(page)
    header = nav.get_by_role("button", name="System", exact=True)
    settings = nav.get_by_role("link", name="Settings", exact=True)
    expect(settings).to_be_visible()

    header.click()
    expect(header).to_have_attribute("aria-expanded", "false")
    expect(settings).to_have_count(0)

    page.reload()
    expect(nav.get_by_role("button", name="System", exact=True)).to_have_attribute(
        "aria-expanded", "false"
    )
    expect(nav.get_by_role("link", name="Settings", exact=True)).to_have_count(0)

    # The stored collapse never hides the page you are on.
    page.goto("/admin/settings/")
    expect(nav.get_by_role("link", name="Settings", exact=True)).to_be_visible()
    expect(nav.get_by_role("button", name="System", exact=True)).to_be_disabled()


def test_nested_child_owns_the_active_highlight(admin_page: Page) -> None:
    page = admin_page
    nav = _nav(page)
    expect(nav.get_by_role("link", name="Users", exact=True)).to_be_visible()
    if nav.get_by_role("link", name="Background tasks", exact=True).count() == 0:
        pytest.skip("background_tasks module not installed in this environment")

    page.goto("/admin/background-tasks/logs")
    logs = nav.get_by_role("link", name="Logs", exact=True)
    expect(logs).to_have_attribute("aria-current", "page")
    expect(nav.get_by_role("link", name="Background tasks", exact=True)).not_to_have_attribute(
        "aria-current", "page"
    )
    expect(nav.locator("[aria-current='page']")).to_have_count(1)
