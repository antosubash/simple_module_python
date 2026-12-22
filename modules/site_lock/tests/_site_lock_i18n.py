"""The module's real catalogues, for tests that do not boot a host."""

from pathlib import Path
from types import SimpleNamespace

import site_lock
from simple_module_core.localization.i18n import I18nRegistry, Translator

_LOCALES = Path(site_lock.__file__).parent / "locales"


def registry() -> I18nRegistry:
    found = I18nRegistry(default_locale="en", supported_locales=["en", "de"])
    found.add_source("site_lock", _LOCALES)
    found.load()
    return found


def translator(locale: str = "en") -> Translator:
    return Translator(registry(), locale=locale, default_locale="en")


def host_services(secret_key: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        i18n_registry=registry(),
        settings=SimpleNamespace(
            secret_key=secret_key,
            i18n_default_locale="en",
            i18n_supported_locales=["en", "de"],
            i18n_cookie_name="lang",
        ),
    )
