"""PostgreSQL page reads return the checkout before response processing."""

import pytest
from audit_log.core.constants import ACTION_UPDATED
from audit_log.entries.service import AuditLogService
from audit_log.models import AuditEntry
from simple_module_db.engine.transaction import finalize_session


@pytest.mark.postgres
async def test_page_and_past_end_preserve_filtered_total_and_release_read(app):
    async with app.state.sm.db.session_factory() as db:
        for i, kind in enumerate(("Widget", "Other", "Widget")):
            db.add(
                AuditEntry(entity_type=kind, entity_id=str(i), action=ACTION_UPDATED, changes=[])
            )
        completed = []
        db.on_commit(lambda: completed.append(True))
        await db.commit()
        service = AuditLogService(db)
        first = await service.list_entries(entity_type="Widget", page_size=1)
        assert not db.in_transaction()
        assert len(first.items) == 1
        assert first.items[0].entity_type == "Widget"
        past = await service.list_entries(entity_type="Widget", page_size=1, page=3)
        assert not db.in_transaction()
        assert past.items == []
        assert first.total == past.total == 2
        assert completed == []
        await finalize_session(db)
        assert completed == [True]


@pytest.mark.postgres
async def test_csv_releases_before_waiting_for_consumer(app):
    from audit_log.entries.export import stream_csv
    from audit_log.entries.filters import EntryFilters
    from simple_module_core.access.user_directory import get_user_directory

    factory = app.state.sm.db.session_factory
    async with factory() as db:
        db.add(AuditEntry(entity_type="Widget", entity_id="1", action=ACTION_UPDATED, changes=[]))
        await finalize_session(db)

    async with factory() as db:
        stream = stream_csv(
            AuditLogService(db),
            db,
            app.state.sm.audit_links,
            get_user_directory(app),
            EntryFilters(entity_type="Widget"),
            set(),
        )
        try:
            await anext(stream)  # header
            assert "Widget" in await anext(stream)
            assert not db.in_transaction()
        finally:
            await stream.aclose()
