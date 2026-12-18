"""Shared test Settings factory for fixtures and build_test_app."""

from __future__ import annotations

from simple_module_hosting.config.settings import Settings

from simple_module_test.db.database import database_url_for_tests


def build_test_settings() -> Settings:
    """Return isolated test Settings unaffected by developer env or .env files."""
    return Settings(
        _env_file=None,
        database_url=database_url_for_tests(),
        environment="testing",
        secret_key="test-secret-key",
        multi_tenant=True,
        tenant_header="X-Tenant-ID",
        auth_provider="users",
        vite_dev_url="http://localhost:5050",
        in_process_scheduler=False,
    )
