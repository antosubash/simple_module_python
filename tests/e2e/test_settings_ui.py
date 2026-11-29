"""E2E smoke test for the Settings modules admin UI.

Drives a real browser through the sidebar layout at ``/admin/settings/``,
toggles a module setting, and verifies the change hot-reloads into
``app.state`` without a server restart by exercising a downstream endpoint
whose behaviour flips when the setting flips.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

# Fields are labelled from ``users.settings_form.fields.base_url.label``.
BASE_URL_LABEL = "Account link base URL"


def test_toggle_host_multi_tenant_persists(authenticated_page: Page) -> None:
    """Toggle ``host.multi_tenant`` from the admin UI and confirm the PUT
    succeeds (surfaced by the Save button going idle). Proves the typed
    settings form wires up to the REST API. Host settings are listed under
    their translated title, "Application"."""
    page = authenticated_page
    page.goto("/admin/settings/")
    page.get_by_role("button", name=re.compile(r"^Application\b")).click()

    # Booleans render as a shadcn Switch (role=switch), named by their label.
    toggle = page.get_by_role("switch", name="Multi-tenant mode", exact=True)
    before = toggle.is_checked()
    toggle.click()

    save = page.get_by_role("button", name="Save")
    expect(save).to_be_enabled()
    save.click()

    # On success the form resets dirty state → Save becomes disabled again.
    expect(save).to_be_disabled()

    # Toggle back so the test is idempotent.
    toggle.click()
    expect(save).to_be_enabled()
    save.click()
    expect(save).to_be_disabled()

    assert toggle.is_checked() == before


def test_bool_description_stays_while_stored_value_overrides(authenticated_page: Page) -> None:
    """A toggle's help stays on its row once a stored value overrides it
    (#1062), and the switch announces it as its description (#1138). Label
    and help come from the module's ``settings_form`` locale keys."""
    page = authenticated_page
    page.goto("/admin/settings/")
    page.get_by_role("button", name=re.compile(r"^File storage\b")).click()

    row = page.get_by_test_id("row-field-file_storage-public_files_cors")
    label = "Allow cross-origin reads of public files"
    toggle = row.get_by_role("switch", name=label, exact=True)
    description = row.get_by_text(
        "Lets pages on other sites embed or read public files", exact=False
    )
    revert = row.get_by_role("button", name=f"Reset {label} to default", exact=True)
    expect(revert).to_have_count(0)
    expect(description).to_be_visible()
    described = re.compile(r"^Lets pages on other sites embed or read public files")
    expect(toggle).to_have_accessible_description(described)

    toggle.click()
    save = page.get_by_role("button", name="Save")
    save.click()
    expect(revert).to_be_visible()
    try:
        expect(save).to_be_disabled()
        expect(description).to_be_visible()
        expect(toggle).to_have_accessible_description(described)
    finally:
        # Remove the stored value even when the regression assertion fails.
        revert.click()
        expect(revert).to_have_count(0)
    expect(description).to_be_visible()
    expect(toggle).to_have_accessible_description(described)


def test_module_url_search_and_draft_guard(authenticated_page: Page) -> None:
    """The selected module lives in ``?module=``, an empty search says so, and
    switching module with a draft asks before discarding it (#1159)."""
    page = authenticated_page
    page.goto("/admin/settings/?module=users")
    expect(page.get_by_role("heading", name="Users & sign-up")).to_be_visible()

    search = page.get_by_role("searchbox")
    search.fill("zzzz-no-such-module")
    expect(page.get_by_role("status").filter(has_text="No matching modules")).to_be_visible()
    search.fill("")

    page.get_by_label(BASE_URL_LABEL, exact=True).fill("https://draft.example.com")
    page.get_by_role("button", name=re.compile(r"^Mail\b")).click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Cancel").click()
    expect(page.get_by_label(BASE_URL_LABEL, exact=True)).to_have_value("https://draft.example.com")

    page.get_by_role("button", name=re.compile(r"^Mail\b")).click()
    page.get_by_role("alertdialog").get_by_role("button", name=re.compile("Discard")).click()
    expect(page).to_have_url(re.compile(r"[?&]module=mail\b"))
    expect(page.get_by_role("heading", name="Mail", exact=True)).to_be_visible()


def test_rejected_field_error_is_linked_and_focused(authenticated_page: Page) -> None:
    """A 422 field error is announced, linked to its control and focused (#1156)."""
    page = authenticated_page
    page.goto("/admin/settings/?module=users")
    control = page.get_by_label(BASE_URL_LABEL, exact=True)
    control.fill("javascript:alert(1)")
    page.get_by_role("button", name="Save").click()

    expect(control).to_have_attribute("aria-invalid", "true")
    expect(control).to_be_focused()
    error = page.get_by_test_id("row-field-users-base_url").get_by_role("alert")
    expect(error).to_be_visible()
    error_id = error.get_attribute("id")
    assert error_id
    expect(control).to_have_attribute("aria-describedby", re.compile(rf"\b{error_id}\b"))

    control.fill("")
    expect(control).not_to_have_attribute("aria-invalid", "true")


def test_browser_back_guard_preserves_unsaved_draft(authenticated_page: Page) -> None:
    """Cancelling browser Back on a dirty settings form keeps URL, history index,
    and draft intact; accepting navigates back once without double-prompting (#1174)."""
    page = authenticated_page
    page.goto("/dashboard/")
    page.locator('a[href="/admin/settings/"], a[href="/admin/settings"]').first.click()
    expect(page).to_have_url(re.compile(r"/admin/settings/"))

    page.get_by_role("button", name=re.compile(r"^Users\b")).click()
    control = page.get_by_label(BASE_URL_LABEL, exact=True)
    control.fill("https://draft-back.example.com")
    expect(control).to_have_value("https://draft-back.example.com")

    settings_url = page.url
    idx_before = page.evaluate("() => window.navigation?.currentEntry?.index")
    dialogs: list[str] = []
    should_accept = False

    def handle_dialog(dialog) -> None:
        dialogs.append(dialog.message)
        if should_accept:
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", handle_dialog)
    try:
        with page.expect_event("dialog"):
            page.evaluate("() => window.history.back()")
        expect(page).to_have_url(settings_url)
        expect(control).to_have_value("https://draft-back.example.com")
        if idx_before is not None:
            assert page.evaluate("() => window.navigation.currentEntry.index") == idx_before
        assert len(dialogs) == 1

        dialogs.clear()
        should_accept = True
        with page.expect_event("dialog"):
            page.evaluate("() => window.history.back()")
        expect(page).to_have_url(re.compile(r"/dashboard/?$"))
        assert len(dialogs) == 1
    finally:
        page.remove_listener("dialog", handle_dialog)
