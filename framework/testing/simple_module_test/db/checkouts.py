"""Opt-in pytest guard for PostgreSQL checkouts still held after fixture teardown."""

from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlalchemy.pool import Pool

from simple_module_test.db.database import database_is_postgres


class PostgresCheckouts:
    def __init__(self) -> None:
        self.active: set[int] = set()

    def checkout(self, connection, record, proxy) -> None:
        driver = type(connection).__module__
        if driver.startswith(("sqlalchemy.dialects.postgresql.", "psycopg", "asyncpg")):
            self.active.add(id(record))

    def checkin(self, connection, record) -> None:
        # Invalidated connections may be returned with connection=None.
        self.active.discard(id(record))

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_teardown(self):
        yield
        if self.active:
            leaked = len(self.active)
            self.active.clear()
            pytest.fail(f"{leaked} PostgreSQL checkout(s) still held after test teardown")


def pytest_configure(config: pytest.Config) -> None:
    if database_is_postgres():
        guard = PostgresCheckouts()
        config.pluginmanager.register(guard)
        event.listen(Pool, "checkout", guard.checkout)
        event.listen(Pool, "checkin", guard.checkin)

        def cleanup():
            event.remove(Pool, "checkout", guard.checkout)
            event.remove(Pool, "checkin", guard.checkin)

        config.add_cleanup(cleanup)
