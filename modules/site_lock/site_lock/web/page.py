"""Render the standalone unlock page.

Kept out of ``middleware.py`` so the escaping and ``next``-sanitisation rules
can be unit-tested without an ASGI harness, and so both files stay well under
the 300-line cap.
"""

from __future__ import annotations

import html
import importlib.resources
from collections.abc import Mapping
from string import Template

from simple_module_core.localization.i18n import Translator
from simple_module_core.web.redirect_safety import safe_next as _safe_next

__all__ = ["render_unlock_page"]

_TEMPLATE = Template(
    (importlib.resources.files(__package__) / "templates" / "unlock.html").read_text(
        encoding="utf-8"
    )
)

_ERROR_BLOCK = '<p class="error" role="alert">{message}</p>'
_DARK_LOGO = '<source srcset="{url}" media="(prefers-color-scheme: dark)">'


def render_unlock_page(
    translator: Translator,
    *,
    brand: Mapping[str, str | None],
    message: str = "",
    error_key: str = "",
    next_url: str = "/",
) -> str:
    """Render the gate page in the visitor's language. Every value is HTML-escaped.

    ``brand`` is hosting's ``branding_head()``.
    """

    def text(key: str) -> str:
        return html.escape(translator.t(f"site_lock.gate.{key}"))

    def attr(value: str | None) -> str:
        return html.escape(value or "", quote=True)

    def image(url: str | None) -> str:
        # Without ``?v=`` the browser revalidates. The version is the platform's,
        # and a tenant's own upload would not change it.
        return attr((url or "").partition("?")[0])

    # Untranslated text falls back to the default locale: declare that language.
    translated = translator.has("site_lock.gate.title")
    lang = translator.locale if translated else translator.default_locale
    dark_logo = brand["logo_dark_url"]
    return _TEMPLATE.safe_substitute(
        lang=attr(lang),
        app_name=attr(brand["app_name"]),
        favicon=image(brand["favicon_url"]),
        logo=image(brand["logo_url"]),
        dark_logo=_DARK_LOGO.format(url=image(dark_logo)) if dark_logo else "",
        title=text("title"),
        password_label=text("password"),
        submit=text("submit"),
        message=html.escape(message) if message else text("default_message"),
        error=_ERROR_BLOCK.format(message=text(error_key)) if error_key else "",
        next_url=html.escape(_safe_next(next_url), quote=True),
    )
