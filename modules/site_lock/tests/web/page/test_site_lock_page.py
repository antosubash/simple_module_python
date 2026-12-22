"""Gate page rendering, escaping, and next-target sanitisation."""

from __future__ import annotations

import pytest
from _site_lock_i18n import translator
from simple_module_core.web.redirect_safety import safe_next
from site_lock.web.page import render_unlock_page

BRAND = {
    "app_name": "Acme",
    "theme_color": None,
    "favicon_url": "data:image/svg+xml,icon",
    "logo_url": "data:image/svg+xml,mark",
    "logo_dark_url": None,
}


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "//evil.example/path",
        "https://evil.example",
        "http://evil.example",
        "/\\evil.example",
        "evil",
        "/ok\r\nSet-Cookie: x=1",
    ],
)
def test_safe_next_rejects_offsite_and_injection(raw: str | None) -> None:
    assert safe_next(raw) == "/"


@pytest.mark.parametrize("raw", ["/", "/dashboard/", "/users/me"])
def test_safe_next_allows_same_site_paths(raw: str) -> None:
    assert safe_next(raw) == raw


def test_message_is_html_escaped() -> None:
    html = render_unlock_page(translator(), brand=BRAND, message="<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_error_is_rendered_in_the_visitors_language() -> None:
    html = render_unlock_page(translator("de"), brand=BRAND, error_key="wrong_password")
    assert '<p class="error" role="alert">Falsches Passwort.</p>' in html
    assert "$" not in html  # every placeholder was filled


def test_no_error_block_when_no_error() -> None:
    assert 'role="alert"' not in render_unlock_page(translator(), brand=BRAND)


def test_next_is_embedded_as_a_hidden_field() -> None:
    html = render_unlock_page(translator(), brand=BRAND, next_url="/dashboard/")
    assert 'name="next"' in html
    assert "/dashboard/" in html


def test_offsite_next_is_neutralised_in_the_form() -> None:
    html = render_unlock_page(translator(), brand=BRAND, next_url="//evil.example")
    assert "evil.example" not in html


def test_page_is_self_contained() -> None:
    html = render_unlock_page(translator(), brand=BRAND)
    # Without uploaded images a locked site serves exactly one document.
    assert "<script" not in html.lower()
    assert html.count("src=") == 1
    assert 'src="data:image/' in html
    assert 'rel="stylesheet"' not in html.lower()
    assert 'method="post"' in html.lower()
    assert 'name="password"' in html


def test_page_shows_the_apps_name_and_logo() -> None:
    brand = {
        **BRAND,
        "app_name": "Acme <Labs>",
        "logo_url": "/api/branding/logo?v=1",
        "logo_dark_url": "/api/branding/logo-dark?v=2",
    }
    html = render_unlock_page(translator(), brand=brand)
    assert "<title>Protected - Acme &lt;Labs&gt;</title>" in html
    assert "<span>Acme &lt;Labs&gt;</span>" in html
    # No ``?v=``: the URL would stay the same when a tenant uploads its own logo.
    assert '<img src="/api/branding/logo" alt="">' in html
    assert 'srcset="/api/branding/logo-dark" media="(prefers-color-scheme: dark)"' in html


def test_no_dark_variant_when_only_one_logo_is_set() -> None:
    assert "<source" not in render_unlock_page(translator(), brand=BRAND)


def test_a_language_without_a_translation_is_declared_as_the_default() -> None:
    html = render_unlock_page(translator("fr"), brand=BRAND)
    assert '<html lang="en">' in html
    assert "This site is not public yet." in html
