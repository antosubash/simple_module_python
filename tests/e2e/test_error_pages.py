"""E2E tests for the error content-negotiation contract.

Browser navigations get the rendered Inertia error page — including on
``/api/*`` paths, because a navigation sends ``Accept: text/html`` — while
fetch-style callers get a JSON ``{"detail": ...}`` body. Pinned here
end-to-end because the split lives in middleware ordering + exception
handlers that unit tests can only exercise piecewise.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_missing_view_path_renders_error_page(authenticated_page: Page) -> None:
    """A browser navigation to a bogus view path gets the rendered error page."""
    page = authenticated_page
    response = page.goto("/definitely/not/a/real/route")
    assert response is not None
    assert response.status == 404
    assert "text/html" in (response.headers.get("content-type") or "")
    # The Inertia error page mounts the app shell — raw JSON would have neither.
    expect(page.locator("#app")).to_be_attached()


def test_browser_navigation_to_missing_api_path_keeps_the_page(authenticated_page: Page) -> None:
    """Explicit text/html (a navigation) wins over the /api/* path rule."""
    page = authenticated_page
    response = page.goto("/api/definitely-not-a-real-endpoint")
    assert response is not None
    assert response.status == 404
    assert "text/html" in (response.headers.get("content-type") or "")
    expect(page.locator("#app")).to_be_attached()


def test_fetch_callers_get_json_detail(authenticated_page: Page) -> None:
    """API-shaped requests get the JSON error body, with and without Accept."""
    page = authenticated_page

    explicit = page.request.get(
        "/api/definitely-not-a-real-endpoint",
        headers={"Accept": "application/json"},
    )
    assert explicit.status == 404
    assert "detail" in explicit.json()

    # No Accept preference at all — the /api/* path rule alone selects JSON.
    bare = page.request.get(
        "/api/definitely-not-a-real-endpoint",
        headers={"Accept": "*/*"},
    )
    assert bare.status == 404
    assert "detail" in bare.json()


def test_admin_not_found_renders_inside_the_admin_shell(authenticated_page: Page) -> None:
    """A missing admin record keeps the admin in the admin layout (#422)."""
    page = authenticated_page
    response = page.goto("/admin/users/00000000-0000-0000-0000-000000000000")
    assert response is not None
    assert response.status == 404
    expect(page.get_by_role("heading", level=1)).to_be_visible(timeout=10_000)
    # The admin panel badge links to /admin; the bare public error page has none.
    expect(page.locator("a[href='/admin']").first).to_be_attached()


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "1e999"])
def test_non_finite_number_in_json_body_is_a_422(authenticated_page: Page, raw: str) -> None:
    """A non-finite number echoed back in the validation detail is not a 500 (#1364)."""
    response = authenticated_page.request.post(
        "/api/file-storage/uploads",
        # Raw bytes: Playwright would JSON-encode a str body into a JSON string.
        data=f'{{"filename": "a.bin", "total_size": {raw}, "content_type": "text/plain"}}'.encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    assert response.status == 422, response.text()
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", "total_size"]
    assert error["input"] in {"NaN", "Infinity"}
