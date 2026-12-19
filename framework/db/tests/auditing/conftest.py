"""Shared fixtures for auditing tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from _audit_models import AuditBase
from simple_module_db.auditing.audit import AuditRecord
from simple_module_db.engine.session import init_db
from simple_module_db.models.listeners import register_listeners
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def audit_records() -> list[AuditRecord]:
    return []


@pytest.fixture
async def audit_session(audit_records: list[AuditRecord]) -> AsyncGenerator[AsyncSession, None]:
    """Session backed by in-memory SQLite with listeners registered."""
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    db_state.audit_callback = lambda session, records: audit_records.extend(records)
    try:
        register_listeners(db_state)
        async with db_state.engine.begin() as conn:
            await conn.run_sync(AuditBase.metadata.create_all)
        async with db_state.session_factory() as session:
            yield session
    finally:
        await db_state.engine.dispose()
