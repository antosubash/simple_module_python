"""Hardcoded catalog of installable SimpleModule modules.

Each :class:`ModuleEntry` declares the PyPI package name, a human display
name, direct ``requires`` (other catalog keys), and an optional
``recipe`` key for post-scaffold actions handled by :mod:`.recipes`.

:func:`expand_deps` takes a user-selected subset and returns a
topologically ordered superset including every transitive requirement,
plus the list of ``(added, required_by)`` pairs for printing back to the
user.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

__all__ = [
    "CATALOG",
    "EXTERNAL_AUTH_PROVIDERS",
    "PRESETS",
    "ModuleEntry",
    "expand_deps",
    "preset_modules",
]


@dataclass(frozen=True)
class ModuleEntry:
    name: str
    package: str
    display: str
    requires: tuple[str, ...] = field(default_factory=tuple)
    recipe: str | None = None


CATALOG: dict[str, ModuleEntry] = {
    "auth": ModuleEntry("auth", "simple_module_auth", "Auth"),
    # ``requires`` covers each module's ``depends_on`` (pinned by a test).
    "users": ModuleEntry("users", "simple_module_users", "Users", requires=("auth",)),
    "permissions": ModuleEntry(
        "permissions",
        "simple_module_permissions",
        "Permissions",
        requires=("auth",),
    ),
    "tenants": ModuleEntry("tenants", "simple_module_tenants", "Tenants", requires=("auth",)),
    "dashboard": ModuleEntry("dashboard", "simple_module_dashboard", "Dashboard"),
    "settings": ModuleEntry("settings", "simple_module_settings", "Settings"),
    "feature_flags": ModuleEntry("feature_flags", "simple_module_feature_flags", "Feature Flags"),
    "file_storage": ModuleEntry(
        "file_storage",
        "simple_module_file_storage",
        "File Storage",
    ),
    "background_tasks": ModuleEntry(
        "background_tasks",
        "simple_module_background_tasks",
        "Background Tasks",
        recipe="background_tasks",
    ),
    "site_lock": ModuleEntry(
        "site_lock",
        "simple_module_site_lock",
        "Site Lock",
        requires=("auth",),
    ),
    "oidc": ModuleEntry("oidc", "simple_module_oidc", "OIDC", requires=("auth",)),
    "audit_log": ModuleEntry("audit_log", "simple_module_audit_log", "Audit Log"),
    "keycloak": ModuleEntry("keycloak", "simple_module_keycloak", "Keycloak", requires=("auth",)),
    "next_identity": ModuleEntry(
        "next_identity", "simple_module_next_identity", "Next-Identity", requires=("auth",)
    ),
    "mail": ModuleEntry("mail", "simple_module_mail", "Mail", requires=("settings",)),
    "sharing": ModuleEntry("sharing", "simple_module_sharing", "Sharing"),
    "api_tokens": ModuleEntry(
        "api_tokens", "simple_module_api_tokens", "API Tokens", requires=("auth",)
    ),
    "branding": ModuleEntry(
        "branding",
        "simple_module_branding",
        "Branding",
        requires=("settings", "file_storage"),
    ),
}


PRESETS: dict[str, tuple[str, ...]] = {
    "minimal": ("users",),
    "standard": ("users", "dashboard", "permissions"),
    "full": tuple(CATALOG),
}


#: Modules that sign users in through an identity provider instead of Users.
EXTERNAL_AUTH_PROVIDERS = ("oidc", "keycloak", "next_identity")


def preset_modules(preset: str, extra: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """Return ``(modules to expand, dropped)`` for a preset plus ``--with`` extras.

    Choosing ``oidc``/``keycloak``/``next_identity`` means the host signs in through that
    provider. A preset's ``users`` would only be installed and then removed at
    boot by auth-provider selection, so it is left out (and reported). Naming
    ``users`` in ``extra`` keeps both installed.
    """
    extra_list = list(extra)
    base = list(PRESETS[preset])
    dropped: list[str] = []
    wants_provider = any(name in extra_list for name in EXTERNAL_AUTH_PROVIDERS)
    if "users" in base and "users" not in extra_list and wants_provider:
        base.remove("users")
        dropped.append("users")
    return [*base, *extra_list], dropped


def expand_deps(selected: Iterable[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Return ``(topo-ordered resolved list, [(added, required_by), ...])``.

    Raises :class:`KeyError` if any input name is missing from the
    catalog. The error message lists the available catalog keys so a
    user typo (`--with=does_not_exist`) is self-correcting.
    """
    selected_list = list(selected)
    for name in selected_list:
        if name not in CATALOG:
            available = ", ".join(sorted(CATALOG))
            raise KeyError(f"unknown module: {name!r}; available: {available}")

    explicit = set(selected_list)
    resolved: list[str] = []
    in_resolved: set[str] = set()
    added: list[tuple[str, str]] = []

    def _visit(name: str, required_by: str | None) -> None:
        if name in in_resolved:
            return
        for dep in CATALOG[name].requires:
            _visit(dep, required_by=name)
        resolved.append(name)
        in_resolved.add(name)
        if required_by is not None and name not in explicit:
            added.append((name, required_by))

    for name in selected_list:
        _visit(name, required_by=None)
    return resolved, added
