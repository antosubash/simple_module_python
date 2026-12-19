"""Tests for ref-counted per-session audit suppression."""

from __future__ import annotations

import pytest
from _audit_models import AuditBase, AuditTestItem
from simple_module_db.auditing import is_audit_suppressed, suppress_audit
from simple_module_db.auditing.audit import AuditRecord
from simple_module_db.auditing.bulk_audit import UnauditedWriteError
from simple_module_db.engine.session import init_db
from simple_module_db.models.listeners import register_listeners
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession


async def test_suppress_audit_skips_capture_while_other_writes_stay_audited(
    audit_session: AsyncSession, audit_records: list[AuditRecord]
) -> None:
    assert not is_audit_suppressed(audit_session)

    with suppress_audit(audit_session):
        assert is_audit_suppressed(audit_session)
        with suppress_audit(audit_session):
            assert is_audit_suppressed(audit_session)
            audit_session.add(AuditTestItem(name="seeded", value=1))
            await audit_session.flush()
        assert is_audit_suppressed(audit_session)
        audit_session.add(AuditTestItem(name="seeded-outer", value=2))
        await audit_session.flush()

    assert not is_audit_suppressed(audit_session)
    assert audit_records == []

    audit_session.add(AuditTestItem(name="manual-edit", value=3))
    await audit_session.flush()
    assert len(audit_records) == 1
    assert audit_records[0].entity_type == "AuditTestItem"
    assert audit_records[0].action == "created"


async def test_suppress_audit_resets_counter_on_exception(audit_session: AsyncSession) -> None:
    with pytest.raises(RuntimeError, match="boom"), suppress_audit(audit_session):
        assert is_audit_suppressed(audit_session)
        raise RuntimeError("boom")
    assert not is_audit_suppressed(audit_session)


async def test_suppress_audit_skips_bulk_dml_and_preserves_strict_opt_out_refusal() -> None:
    records: list[AuditRecord] = []
    db_state = init_db("sqlite+aiosqlite:///:memory:")
    db_state.audit_callback = lambda session, recs: records.extend(recs)
    try:
        register_listeners(db_state)
        async with db_state.engine.begin() as conn:
            await conn.run_sync(AuditBase.metadata.create_all)
        async with db_state.session_factory() as session:
            session.add(AuditTestItem(name="initial", value=1))
            await session.flush()
            records.clear()

            with suppress_audit(session):
                await session.execute(update(AuditTestItem).values(name="suppressed"))
            assert records == []

            await session.execute(update(AuditTestItem).values(name="audited"))
            assert len(records) == 1

            db_state.refuse_unaudited_dml = lambda: True
            with suppress_audit(session), pytest.raises(UnauditedWriteError):
                await session.execute(
                    update(AuditTestItem).values(name="rejected").execution_options(sm_audit=False)
                )
            current = (await session.execute(select(AuditTestItem.name))).scalar_one()
            assert current == "audited"
    finally:
        await db_state.engine.dispose()
