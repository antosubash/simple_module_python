"""Invalidation channels Permissions publishes on, for modules that react to them (#1376).

Subscribers and producers share these channel names instead of repeating literals.
The producers import them from here: re-exporting role_invalidation would cycle
through PermissionService back into contracts.schemas.
"""

USER_GRANTS_CHANNEL = "permissions.user_grants"
"""Carries one user id, or ``None`` for "forget every user"."""

ROLE_GRANTS_CHANNEL = "permissions.role_grants"
"""Committed role grants changed; every worker reloads them (key unused)."""

__all__ = ["ROLE_GRANTS_CHANNEL", "USER_GRANTS_CHANNEL"]
