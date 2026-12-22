"""Module-wide fixtures; shared fixtures come from simple_module_test."""

import pytest


@pytest.fixture(autouse=True)
def _skip_api_tests_without_tenants(request: pytest.FixtureRequest) -> None:
    """``tenant_client`` signs in to a real organisation, so it needs ``tenants``.

    Service-level tests do not; add the module with ``smpy add tenants``.
    """
    if "tenant_client" in request.fixturenames:
        pytest.importorskip("tenants", reason="API tests need the tenants module")
