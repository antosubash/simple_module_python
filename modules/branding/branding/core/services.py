"""Module-scoped state container.

Stored as ``app.state.branding`` by
:meth:`BrandingModule.register_settings` (via ``register_module_settings``).
``settings`` is hot-swapped by ``settings.module_settings.reload.apply_changes_and_reload`` when
an admin saves changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from branding.core.settings import BrandingSettings
from branding.core.tenant_branding import TenantCache


@dataclass
class BrandingServices:
    """Branding module singletons."""

    settings: BrandingSettings
    #: Per-app cache of tenants' merged branding (see ``tenant_branding``).
    tenant_cache: TenantCache = field(default_factory=TenantCache)

    @property
    def favicon_url(self) -> str | None:
        """The favicon URL, or ``None`` when no custom favicon is set.

        Exposed here so the root template can emit ``<link rel="icon">`` before
        React hydrates, without framework code learning branding's route shape:
        ``branding_head`` reads this attribute duck-typed, exactly as it already
        reads ``settings.app_name``. Keeps the SM009 framework→plugin boundary
        intact — branding owns the URL, the framework only forwards it.
        """
        from branding.core.constants import FAVICON_URL
        from branding.web.shared_props import asset_url

        return asset_url(FAVICON_URL, self.settings.favicon_file_id)

    @property
    def logo_url(self) -> str | None:
        """The logo URL, or ``None`` when no logo is set. Read like :attr:`favicon_url`."""
        from branding.core.constants import LOGO_URL
        from branding.web.shared_props import asset_url

        return asset_url(LOGO_URL, self.settings.logo_file_id)

    @property
    def logo_dark_url(self) -> str | None:
        """The logo for dark surfaces, or ``None`` when only one logo is set."""
        from branding.core.constants import LOGO_DARK_URL
        from branding.web.shared_props import asset_url

        return asset_url(LOGO_DARK_URL, self.settings.logo_dark_file_id)
