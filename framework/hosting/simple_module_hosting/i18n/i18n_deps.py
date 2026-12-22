"""FastAPI dependency for request-scoped Translator resolution."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from simple_module_core.localization.i18n import Translator

from simple_module_hosting.i18n.i18n_middleware import resolve_locale


def request_translator(request: Request) -> Translator:
    """The request's translator, also for middleware that runs before ``LocaleMiddleware``."""
    settings = request.app.state.sm.settings
    default = settings.i18n_default_locale
    locale = getattr(request.state, "locale", None)
    if locale is None:
        locale = resolve_locale(
            request,
            supported=settings.i18n_supported_locales,
            default_locale=default,
            cookie_name=settings.i18n_cookie_name,
        )
    return Translator(request.app.state.sm.i18n_registry, locale=locale, default_locale=default)


async def get_translator(request: Request) -> Translator:
    """Resolve a Translator bound to ``request.state.locale``.

    Reads the registry from ``request.app.state.sm.i18n_registry`` and the
    default locale from ``request.app.state.sm.settings.i18n_default_locale``.

    ``request.state.locale`` is populated by LocaleMiddleware.
    """
    sm = request.app.state.sm
    default_locale = sm.settings.i18n_default_locale
    locale = getattr(request.state, "locale", default_locale)
    return Translator(sm.i18n_registry, locale=locale, default_locale=default_locale)


TranslatorDep = Annotated[Translator, Depends(get_translator)]
