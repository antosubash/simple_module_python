"""Invalidation channels Tenants publishes on, for modules that react to them (#1376).

Subscribe with these constants instead of string literals, so a rename upstream
fails at import time.
"""

from __future__ import annotations

from tenants.core.constants import HOSTS_INVALIDATION_CHANNEL as HOSTS_CHANNEL
from tenants.core.constants import INVALIDATION_CHANNEL as MEMBERSHIP_CHANNEL

__all__ = ["HOSTS_CHANNEL", "MEMBERSHIP_CHANNEL"]
