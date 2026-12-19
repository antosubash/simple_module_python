"""Tests for ref-counted per-session audit suppression."""

from __future__ import annotations

import pytest
from _audit_models import AuditTestItem, PartialExcludeModel
from simple_module_db import is_audit_suppressed, suppress_audit
from simple_module_db.auditing.audit import AuditRecord
from simple_module_db.auditing.bulk_audit import UnauditedWriteError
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


async def test_suppress_audit_only_applies_to_flushes_inside_block(
    audit_session: AsyncSession, audit_records: list[AuditRecord]
) -> None:
    with suppress_audit(audit_session):
        audit_session.add(AuditTestItem(name="deferred-flush", value=9))
    assert audit_records == []
    await audit_session.flush()
    assert len(audit_records) == 1
    assert audit_records[0].entity_type == "AuditTestItem"


async def test_suppress_audit_skips_bulk_dml_and_preserves_strict_refusal(audited) -> None:
    state, session, recorder = audited

    with suppress_audit(session):
        await session.execute(
            update(AuditTestItem).where(AuditTestItem.value == 0).values(name="suppressed")
        )
    assert recorder.records == []

    await session.execute(
        update(AuditTestItem).where(AuditTestItem.value == 0).values(name="audited")
    )
    assert len(recorder.records) == 1

    state.refuse_unaudited_dml = lambda: True
    for stmt in (
        update(AuditTestItem).where(AuditTestItem.value == 0).values(name="rejected-suppressed"),
        update(AuditTestItem)
        .where(AuditTestItem.value == 0)
        .values(name="rejected-opt-out")
        .execution_options(sm_audit=False),
    ):
        with suppress_audit(session), pytest.raises(UnauditedWriteError):
            await session.execute(stmt)

    current = (
        await session.execute(select(AuditTestItem.name).where(AuditTestItem.value == 0))
    ).scalar_one()
    assert current == "audited"

    partial = PartialExcludeModel(username="u", password_hash="h1")
    session.add(partial)
    await session.flush()
    recorder.records.clear()
    with suppress_audit(session):
        await session.execute(
            update(PartialExcludeModel)
            .where(PartialExcludeModel.id == partial.id)
            .values(password_hash="h2")
        )
    assert recorder.records == []
    persisted_hash = (
        await session.execute(
            select(PartialExcludeModel.password_hash).where(PartialExcludeModel.id == partial.id)
        )
    ).scalar_one()
    assert persisted_hash == "h2"
