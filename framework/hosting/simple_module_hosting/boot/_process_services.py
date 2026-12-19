"""Process-wide services the web app wires once at build time (#538, #539, #1458).

Kept out of ``create_app`` so the builder stays a list of phases. All are also
configured by the Celery worker, which never runs ``create_app``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode

from simple_module_hosting.caching.builder import configure_process_cache
from simple_module_hosting.locking.leases import configure_process_leases
from simple_module_hosting.observability.sentry import PROCESS_WEB, init_sentry


def configure_process_services(
    redis_url: str | None,
    *,
    engine: Any,
    cache_store: str = "auto",
    cache_prefix: str = "",
    cache_failover_stores: Sequence[str] = (),
    tenancy_mode: TenancyMode = TenancyMode.SINGLE,
    default_tenant_id: str = DEFAULT_TENANT_ID,
) -> None:
    """Start Sentry and configure process-wide lease and cache backends."""
    init_sentry(PROCESS_WEB)
    configure_process_leases(redis_url, engine=engine)
    configure_process_cache(
        store=cache_store,
        prefix=cache_prefix,
        failover_stores=cache_failover_stores,
        redis_url=redis_url,
        engine=engine,
        tenancy_mode=tenancy_mode,
        default_tenant_id=default_tenant_id,
    )
