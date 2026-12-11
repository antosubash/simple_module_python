"""OAuth / OIDC provider settings, the base of :class:`UsersSettings`.

Split out of ``settings.py`` so the provider fields and their checks sit
together; ``UsersSettings`` inherits every field here, so callers keep reading
them from ``app.state.users.settings``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

from pydantic import Field, field_validator, model_validator
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS
from simple_module_core.settings.settings_base import DbBackedSettings
from simple_module_core.settings.stored_settings import field_error, lenient_dropped_fields
from simple_module_core.settings.url_validation import validate_http_base_url

from users.core._oauth_helpers import (
    DEFAULT_MICROSOFT_DISPLAY_NAME as DEFAULT_MICROSOFT_DISPLAY_NAME,
)
from users.core._oauth_helpers import (
    MICROSOFT_CONSUMERS_TENANT as MICROSOFT_CONSUMERS_TENANT,
)
from users.core._oauth_helpers import (
    entra_issuer_tenant as entra_issuer_tenant,
)
from users.core._oauth_helpers import (
    is_tenant_guid as is_tenant_guid,
)
from users.core._oauth_helpers import (
    normalize_domain as normalize_domain,
)
from users.core._signup_role import _validate_signup_role

logger = logging.getLogger("users.settings")

# Built-in names accepted by the provisioning settings (custom factories are separate).
OAUTH_PROVIDER_NAMES = frozenset({"google", "github", "microsoft", "oidc"})
OAUTH_PROVISIONING_GROUP = "OAuth provisioning"
# Providers whose directory the domain's owner controls: a pinned Entra tenant,
# or the operator's own OIDC IdP (#878). Not Google or GitHub.
DOMAIN_TRUST_PROVIDERS = frozenset({"microsoft", "oidc"})
# Stored OIDC restriction fields whose lenient drop would widen access (#1404).
# If any fails to parse or validate during lenient boot hydration, generic OIDC
# fails closed (provider disabled) until an admin fixes the configuration.
_OIDC_FAIL_CLOSED_FIELDS = frozenset(
    {
        "oauth_oidc_allowed_issuers",
        "oauth_oidc_associate_by_email",
        "oauth_oidc_entra_require_member_claim",
    }
)


class OAuthSettings(DbBackedSettings):
    """Provider credentials and SSO policy for the ``users`` module."""

    @property
    def oidc_failed_closed(self) -> bool:
        """Whether generic OIDC is disabled because a stored restriction failed hydration."""
        return any(name in _OIDC_FAIL_CLOSED_FIELDS for name in lenient_dropped_fields(self))

    def on_lenient_drop(self, dropped: Mapping[str, str]) -> None:
        super().on_lenient_drop(dropped)
        failed = tuple(sorted(name for name in dropped if name in _OIDC_FAIL_CLOSED_FIELDS))
        if failed:
            logger.error(
                "users.oauth.oidc_disabled_invalid_policy — disabling generic OIDC sign-in "
                "because stored restriction setting(s) %s failed validation at hydration; "
                "fix the OIDC settings in the admin UI to re-enable it.",
                ", ".join(failed),
            )

    # OAuth / OIDC providers — configured via the admin settings UI
    # (/settings/modules → Users). Credentials live in the DB-backed settings
    # store and hydrate after boot; secret fields are masked in the UI (the
    # same treatment the SMTP password gets). Provider changes apply live via
    # the SettingsReloaded event — no restart (see users/module.py).
    oauth_google_client_id: str = Field(default="", json_schema_extra={"group": "Google OAuth"})
    oauth_google_client_secret: str = Field(default="", json_schema_extra={"group": "Google OAuth"})
    oauth_github_client_id: str = Field(default="", json_schema_extra={"group": "GitHub OAuth"})
    oauth_github_client_secret: str = Field(default="", json_schema_extra={"group": "GitHub OAuth"})
    # Generic OIDC — any provider that exposes a discovery URL
    # (Keycloak, Authentik, Auth0, Zitadel, ...).
    oauth_oidc_client_id: str = Field(default="", json_schema_extra={"group": "OIDC"})
    oauth_oidc_client_secret: str = Field(default="", json_schema_extra={"group": "OIDC"})
    oauth_oidc_discovery_url: str = Field(default="", json_schema_extra={"group": "OIDC"})
    oauth_oidc_display_name: str = Field(default="OIDC", json_schema_extra={"group": "OIDC"})
    # Link an unlinked OIDC sign-in to an existing local user with a matching
    # verified email. Turn off to link only by stored (iss, sub) identity (#1222).
    oauth_oidc_associate_by_email: bool = Field(default=True, json_schema_extra={"group": "OIDC"})
    oauth_oidc_allowed_issuers: list[str] = Field(
        default_factory=list, json_schema_extra={"group": "OIDC"}
    )
    oauth_oidc_trust_email_from_issuer: bool = Field(
        default=False, json_schema_extra={"group": "OIDC"}
    )
    oauth_oidc_entra_require_member_claim: bool = Field(
        default=False, json_schema_extra={"group": "OIDC"}
    )

    @field_validator("oauth_oidc_allowed_issuers")
    @classmethod
    def _valid_oidc_issuers(cls, value: list[str]) -> list[str]:
        for issuer in value:
            if not issuer or issuer != issuer.strip() or "{" in issuer or "}" in issuer:
                raise ValueError("oauth_oidc_allowed_issuers must contain exact issuer URLs")
            validate_http_base_url(issuer, "oauth_oidc_allowed_issuers")
        return value

    @model_validator(mode="after")
    def _validate_oidc_issuer_policy(self) -> OAuthSettings:
        """Issuer-dependent OIDC options need a suitable allowlist (#1402)."""
        tenants = [entra_issuer_tenant(issuer) for issuer in self.oauth_oidc_allowed_issuers]
        if self.oauth_oidc_trust_email_from_issuer and (
            not tenants or any(t is not None and not is_tenant_guid(t) for t in tenants)
        ):
            raise field_error(
                type(self),
                "oauth_oidc_trust_email_from_issuer",
                "oidc_issuer_trust",
                "OIDC email trust requires allowed issuers; Entra issuers must pin "
                "single work/school tenant GUIDs",
                value=True,
                related=["oauth_oidc_allowed_issuers"],
            )
        if self.oauth_oidc_entra_require_member_claim and not any(
            t is not None and is_tenant_guid(t) for t in tenants
        ):
            raise field_error(
                type(self),
                "oauth_oidc_entra_require_member_claim",
                "oidc_entra_member_claim",
                "Requiring the Entra member claim needs an allowed issuer pinning a tenant GUID",
                value=True,
                related=["oauth_oidc_allowed_issuers"],
            )
        return self

    # Microsoft Entra ID / Microsoft accounts. tenant: "common" (any work/school
    # or personal account), "organizations" (work/school only), or a tenant GUID
    # to restrict sign-in to a single Entra tenant.
    oauth_microsoft_client_id: str = Field(
        default="", json_schema_extra={"group": "Microsoft OAuth"}
    )
    oauth_microsoft_client_secret: str = Field(
        default="", json_schema_extra={"group": "Microsoft OAuth"}
    )
    oauth_microsoft_tenant: str = Field(
        default="common", json_schema_extra={"group": "Microsoft OAuth"}
    )
    oauth_microsoft_display_name: str = Field(
        default=DEFAULT_MICROSOFT_DISPLAY_NAME, json_schema_extra={"group": "Microsoft OAuth"}
    )
    # Treat a member account's UPN (the ID token's ``upn`` claim, else ``preferred_username``) as a
    # verified email, so it links to an invited or verified local account (#873).
    # Only effective when the tenant is a GUID: that tenant verified the UPN's
    # domain. Guests (an ``idp`` claim or ``#EXT#``) stay unverified.
    oauth_microsoft_trust_tenant_upn: bool = Field(
        default=False, json_schema_extra={"group": "Microsoft OAuth"}
    )

    # Development and testing only (#879): sign in with Microsoft against a
    # local IdP (a Keycloak realm with Entra-shaped claims) by taking the
    # endpoints, JWKS and issuer from this discovery document. Ignored, with a
    # warning, in any other environment.
    oauth_microsoft_discovery_url: str = Field(
        default="", json_schema_extra={"group": "Microsoft OAuth"}
    )

    def microsoft_discovery_url(self) -> str:
        """The discovery override if it may apply in this process, else ``""``."""
        # Fail closed: an unset SM_ENVIRONMENT (a deployment that forgot it) never
        # counts as development here, unlike the framework's general default.
        if os.environ.get("SM_ENVIRONMENT") not in NON_PROD_ENVIRONMENTS:
            return ""
        return self.oauth_microsoft_discovery_url.strip()

    @model_validator(mode="after")
    def _warn_on_ignored_microsoft_discovery(self) -> OAuthSettings:
        """A production instance must never send Microsoft sign-ins to another IdP."""
        if self.oauth_microsoft_discovery_url.strip() and not self.microsoft_discovery_url():
            logger.warning(
                "users.oauth.microsoft_discovery_ignored — oauth_microsoft_discovery_url is set "
                "but SM_ENVIRONMENT is not explicitly development or testing; Microsoft "
                "sign-in keeps using login.microsoftonline.com."
            )
        return self

    @model_validator(mode="after")
    def _warn_on_ignored_microsoft_trust(self) -> OAuthSettings:
        """The UPN trust policy is inert unless one tenant is pinned by GUID."""
        if self.oauth_microsoft_trust_tenant_upn and not is_tenant_guid(
            self.oauth_microsoft_tenant
        ):
            logger.warning(
                "users.oauth.microsoft_trust_ignored — oauth_microsoft_trust_tenant_upn is on "
                "but oauth_microsoft_tenant=%r is not one work/school tenant GUID; Microsoft "
                "emails stay unverified. Set it to your directory's GUID to trust member UPNs.",
                self.oauth_microsoft_tenant,
            )
        return self

    # Providers that may create an account on first sign-in with ``allow_signup``
    # off (#874), and only when the provider proved the email. Local email and
    # password registration keeps following ``allow_signup`` alone.
    oauth_signup_providers: list[str] = Field(
        default_factory=list, json_schema_extra={"group": OAUTH_PROVISIONING_GROUP}
    )
    # Role for accounts those providers create. Blank: no role until an admin
    # grants one. A name with no matching role is logged and grants nothing.
    oauth_signup_default_role: str = Field(
        default="", json_schema_extra={"group": OAUTH_PROVISIONING_GROUP}
    )

    @field_validator("oauth_signup_providers")
    @classmethod
    def _known_signup_providers(cls, value: list[str]) -> list[str]:
        value = [name.strip().lower() for name in value]
        unknown = sorted(set(value) - OAUTH_PROVIDER_NAMES)
        if unknown:
            known = sorted(OAUTH_PROVIDER_NAMES)
            raise ValueError(f"unknown OAuth provider(s) {unknown}; expected any of {known}")
        return value

    @field_validator("oauth_signup_default_role")
    @classmethod
    def _no_admin_provisioning(cls, value: str) -> str:
        """Auto-granting admin to a provider's whole user base is never the intent."""
        return _validate_signup_role(
            value, "SSO-provisioned accounts cannot get the admin role automatically"
        )

    # Addresses on these domains count as verified for that provider only, e.g.
    # ``{"microsoft": ["iiasa.ac.at"]}`` (#878). Exact domains, no subdomains.
    # Only ``microsoft`` (a member of a pinned tenant GUID) and ``oidc`` (your
    # own IdP) can be listed.
    oauth_trusted_email_domains: dict[str, list[str]] = Field(
        default_factory=dict, json_schema_extra={"group": OAUTH_PROVISIONING_GROUP}
    )
    # Update ``full_name`` from the IdP's display name on every sign-in, not
    # only when the account is created (#877). The email is never changed.
    oauth_sync_profile: bool = Field(
        default=False, json_schema_extra={"group": OAUTH_PROVISIONING_GROUP}
    )

    @field_validator("oauth_trusted_email_domains")
    @classmethod
    def _normalise_trusted_domains(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for provider, domains in value.items():
            name = provider.strip().lower()
            if name not in DOMAIN_TRUST_PROVIDERS:
                allowed = sorted(DOMAIN_TRUST_PROVIDERS)
                raise ValueError(
                    f"domain trust is not available for {provider!r}; allowed: {allowed}. "
                    "Anyone can add an unverified address on any domain to a Google or "
                    "GitHub account, so a domain cannot vouch for it there."
                )
            out[name] = sorted({normalize_domain(domain) for domain in domains})
        return out

    @model_validator(mode="after")
    def _warn_on_ignored_microsoft_domains(self) -> OAuthSettings:
        """Microsoft emails are tenant-editable: a domain needs one pinned tenant."""
        if self.oauth_trusted_email_domains.get("microsoft") and not is_tenant_guid(
            self.oauth_microsoft_tenant
        ):
            logger.warning(
                "users.oauth.trusted_domains_ignored — oauth_trusted_email_domains lists "
                "domains for microsoft but oauth_microsoft_tenant=%r is not one work/school "
                "tenant GUID; those domains are not trusted.",
                self.oauth_microsoft_tenant,
            )
        return self

    def trusted_domains(self, provider: str) -> frozenset[str]:
        """The domains whose addresses ``provider`` may verify (#878)."""
        domains = self.oauth_trusted_email_domains.get(provider, [])
        if provider == "microsoft" and not is_tenant_guid(self.oauth_microsoft_tenant):
            return frozenset()
        return frozenset(domains)
