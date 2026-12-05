"""Invalidation channels Permissions publishes on, for modules that react to them (#1376).

Subscribe with these constants instead of string literals, so a rename upstream
fails at import time. The producers import them from here.
"""

from __future__ import annotations

USER_GRANTS_CHANNEL = "permissions.user_grants"
"""Carries one user id, or ``None`` for "forget every user"."""

ROLE_GRANTS_CHANNEL = "permissions.role_grants"
"""Committed role grants changed; every worker reloads them (key unused)."""

__all__ = ["ROLE_GRANTS_CHANNEL", "USER_GRANTS_CHANNEL"]
