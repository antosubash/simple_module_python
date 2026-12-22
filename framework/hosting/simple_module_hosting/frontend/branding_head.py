"""The app's identity for markup rendered before (or without) React."""

from __future__ import annotations

from simple_module_core.modules.app_state import get_branding, get_host_services
from starlette.requests import Request

from simple_module_hosting.frontend._favicon import default_favicon_data_uri

# Fallback app name when the (optional) branding module isn't installed. Mirrors
# branding's own default so the unbranded title is identical everywhere.
_DEFAULT_APP_NAME = "SimpleModule"


def branding_head(request: Request) -> dict:
    """Branding metadata for the root template's ``<head>``.

    Reads the optional branding module's settings off ``app.state`` by name
    (duck-typed, never imported) so the ``<title>``, ``theme-color`` and
    favicon are already branded *before* React hydrates — otherwise the browser
    paints the default favicon and only swaps on hydration, a visible flicker on
    every full page load. Without branding, uses the resolved host API title,
    then the framework default.

    The favicon URL is read from the module rather than assembled here: branding
    owns its route shape, and framework code must not reach into a plugin
    (SM009). ``BrandingHead`` still applies it client-side too, so a favicon
    changed at runtime updates without a reload. When nothing has been uploaded
    — the state every install starts in — it falls back to a generated mark
    rather than ``None``, because omitting the tag sends the browser to
    ``/favicon.ico``, which this app does not serve.

    ``logo_url`` and ``logo_dark_url`` are for pages served without the frontend
    bundle (site_lock's gate). The logo falls back to the same generated mark;
    the dark one is ``None`` unless set, meaning "use ``logo_url``".
    """
    # A per-request object (same duck shape) wins: branding resolves a tenant's
    # own theme into ``request.state.branding`` from its shared-props provider.
    services = getattr(getattr(request, "state", None), "branding", None) or get_branding(
        request.app
    )
    settings = getattr(services, "settings", None)
    host = getattr(get_host_services(request.app), "settings", None)
    app_name = (
        getattr(settings, "app_name", "") or getattr(host, "api_title", "") or _DEFAULT_APP_NAME
    )
    accent = getattr(settings, "primary_color", "") or ""
    mark = default_favicon_data_uri(app_name, accent)
    return {
        "app_name": app_name,
        "theme_color": accent or None,
        "favicon_url": getattr(services, "favicon_url", None) or mark,
        "logo_url": getattr(services, "logo_url", None) or mark,
        "logo_dark_url": getattr(services, "logo_dark_url", None),
    }


__all__ = ["branding_head"]
