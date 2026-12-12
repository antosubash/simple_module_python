"""E2E smoke test for the app shell — breadcrumb, ⌘K palette, honest lists.

Covers the wireframe/hi-fi shell work end to end: the desktop topbar
renders a section-aware breadcrumb on sub-pages, the command palette
opens and navigates from the keyboard, list views clamp out-of-range
``?page=`` values instead of surfacing an error page, and searches treat
LIKE metacharacters as literal text.
"""

from __future__ import annotations

from urllib.parse import urlencode

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_breadcrumb_names_the_section_on_sub_pages(authenticated_page: Page) -> None:
    page = authenticated_page
    page.goto("/admin/users/add")
    crumb = page.get_by_role("navigation", name="breadcrumb")
    expect(crumb.get_by_role("link", name="Users")).to_be_visible()
    expect(crumb.get_by_text("Add people")).to_be_visible()


def test_command_palette_opens_filters_and_navigates(authenticated_page: Page) -> None:
    page = authenticated_page
    page.goto("/dashboard/")
    expect(page.get_by_role("button", name="Search ⌘K")).to_be_visible()

    page.keyboard.press("Control+k")
    palette = page.get_by_placeholder("Jump to…")
    expect(palette).to_be_visible()
    palette.fill("Audit")
    page.keyboard.press("Enter")
    page.wait_for_url("**/admin/audit-log**", timeout=10_000)

    # Reopen and close with Escape — no navigation this time.
    page.keyboard.press("Control+k")
    expect(page.get_by_placeholder("Jump to…")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_placeholder("Jump to…")).not_to_be_visible()


def test_out_of_range_pages_clamp_instead_of_erroring(authenticated_page: Page) -> None:
    """A stale or hand-edited ?page= must render the list, never an error page."""
    page = authenticated_page
    for url in ("/admin/background-tasks/?page=0", "/admin/background-tasks/?page=99"):
        page.goto(url)
        expect(page.get_by_role("heading", name="Background tasks")).to_be_visible()

    for url in ("/file-storage/?page=0", "/file-storage/?page=99"):
        page.goto(url)
        expect(page.get_by_role("heading", name="File storage")).to_be_visible()


def test_user_search_treats_like_metacharacters_literally(authenticated_page: Page) -> None:
    """A lone "_" is a literal underscore, not the single-character wildcard."""
    page = authenticated_page
    page.goto("/admin/users/?q=_")
    expect(page.get_by_text("No users match these filters")).to_be_visible()


def test_filtered_user_page_clamps_to_matching_account(
    authenticated_page: Page, e2e_username: str
) -> None:
    """An empty page must still fetch the filtered total and retry the last page."""
    page = authenticated_page
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    query = urlencode({"q": e2e_username, "page": 99999})
    page.goto(f"/admin/users/?{query}")
    expect(page.get_by_role("row").filter(has_text=e2e_username)).to_be_visible()
    assert not errors
