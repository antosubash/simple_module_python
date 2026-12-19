"""Reset process services between tests and apps built by the test plugin."""

from collections.abc import Iterator

import pytest
from simple_module_core.cache.manager import reset_cache_manager
from simple_module_core.mailer.mail import reset_mail_sender
from simple_module_core.runtime.context import reset_execution_context
from simple_module_core.runtime.datetimes import reset_clock
from simple_module_core.runtime.leases import reset_lease_backend
from simple_module_core.runtime.memo import reset_request_memo
from simple_module_core.settings.settings_hydrate import env_supplied_fields
from simple_module_hosting.config._api_version import default_api_version
from simple_module_hosting.observability.sentry import reset_sentry


def reset_process_state() -> None:
    """Restore unconfigured services without retaining another app's resources."""
    reset_clock()
    reset_mail_sender()
    reset_cache_manager()
    reset_lease_backend()
    reset_execution_context()
    reset_request_memo()
    reset_sentry()
    env_supplied_fields.cache_clear()
    default_api_version.cache_clear()


@pytest.fixture(autouse=True)
def _reset_process_state() -> Iterator[None]:
    reset_process_state()
    try:
        yield
    finally:
        reset_process_state()
