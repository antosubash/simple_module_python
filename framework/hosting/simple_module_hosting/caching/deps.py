"""FastAPI dependencies for the unified cache API."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from simple_module_core.cache.repository import CacheRepository


def get_cache_dep(request: Request) -> CacheRepository:
    """Return the default :class:`CacheRepository` from ``app.state.sm.cache``."""
    return request.app.state.sm.cache.default()


CacheDep = Annotated[CacheRepository, Depends(get_cache_dep)]

__all__ = ["CacheDep", "get_cache_dep"]
