"""Render the standalone unlock page.

Kept out of ``middleware.py`` so the escaping and ``next``-sanitisation rules
can be unit-tested without an ASGI harness, and so both files stay well under
the 300-line cap.
"""

from __future__ import annotations

import html
import importlib.resources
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


def render_unlock_page(
    translator: Translator,
    *,
    message: str = "",
    error_key: str = "",
    next_url: str = "/",
) -> str:
    """Render the gate page in the visitor's language. Every value is HTML-escaped."""

    def text(key: str) -> str:
        return html.escape(translator.t(f"site_lock.gate.{key}"))

    return _TEMPLATE.safe_substitute(
        lang=html.escape(translator.locale, quote=True),
        title=text("title"),
        password_label=text("password"),
        submit=text("submit"),
        message=html.escape(message) if message else text("default_message"),
        error=_ERROR_BLOCK.format(message=text(error_key)) if error_key else "",
        next_url=html.escape(_safe_next(next_url), quote=True),
    )
