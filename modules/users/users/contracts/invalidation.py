"""Invalidation channels Users publishes on, for modules that react to them (#1376).

Subscribe with ``bus.subscribe(SESSION_VERSION_CHANNEL, handler)`` instead of a
string literal, so a rename upstream fails at import time.
"""

from __future__ import annotations

from users.accounts.session_revocation import CHANNEL as SESSION_VERSION_CHANNEL

__all__ = ["SESSION_VERSION_CHANNEL"]
