"""Integration tests for ``resolve_can_map`` / ``resolve_can`` with ``sharing`` (GH #1349)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from _sharing_support import (
    BYPASS,
    NOTE_POLICY,
    NOTE_TYPE,
    FakeDirectory,
    SharingTestNote,
    create_note_table,
    register_note_type,
)
from sharing.contracts.schemas import ShareGrant
from sharing.core.policy import share_exists_for
from sharing.core.service import SharingService
from simple_module_core.access.resources import (
    ACTION_DELETE,
    ACTION_EDIT,
    ACTION_SHARE,
    ACTION_VIEW,
    ResourcePrincipal,
    ResourceType,
    ResourceTypeRegistry,
)
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.queries.resource_policy import (
    OwnedResourcePolicy,
    resolve_can,
    resolve_can_map,
    select_by_id,
)
from simple_module_db.scoping.tenancy import tenant_context
from sqlalchemy import event

OWNER, VIEWER, EDITOR, MANAGER, STRANGER = (
    str(uuid.UUID(int=n)) for n in (101, 102, 103, 104, 105)
)


@contextmanager
def _count_queries(session):
    bind = session.sync_session.get_bind()
    statements: list[str] = []

    def _on_execute(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(bind, "before_cursor_execute", _on_execute)
    try:
        yield statements
    finally:
        event.remove(bind, "before_cursor_execute", _on_execute)


@pytest.fixture
async def sharing_env(db_session):
    await create_note_table(await db_session.connection())
    registry = ResourceTypeRegistry()
    register_note_type(registry)
    service = SharingService(
        db_session, registry, FakeDirectory(OWNER, VIEWER, EDITOR, MANAGER, STRANGER)
    )
    notes = {
        "view_shared": SharingTestNote(owner_id=uuid.UUID(OWNER), title="view-shared"),
        "edit_shared": SharingTestNote(owner_id=uuid.UUID(OWNER), title="edit-shared"),
        "private": SharingTestNote(owner_id=uuid.UUID(OWNER), title="private"),
        "stranger_own": SharingTestNote(owner_id=uuid.UUID(STRANGER), title="stranger-own"),
    }
    db_session.add_all(notes.values())
    await db_session.flush()
    return service, notes


async def test_resolve_can_map_with_default_sharing_roles_and_query_budget(sharing_env):
    service, notes = sharing_env
    owner = ResourcePrincipal(OWNER)
    editor = ResourcePrincipal(EDITOR)
    viewer = ResourcePrincipal(VIEWER)
    admin = ResourcePrincipal(STRANGER, frozenset({BYPASS}))

    with tenant_context("t1"):
        await service.grant(
            owner,
            ShareGrant(
                resource_type=NOTE_TYPE,
                resource_id=str(notes["view_shared"].id),
                subject_id=VIEWER,
                role=ACTION_VIEW,
            ),
        )
        await service.grant(
            owner,
            ShareGrant(
                resource_type=NOTE_TYPE,
                resource_id=str(notes["view_shared"].id),
                subject_id=EDITOR,
                role=ACTION_VIEW,
            ),
        )
        await service.grant(
            owner,
            ShareGrant(
                resource_type=NOTE_TYPE,
                resource_id=str(notes["edit_shared"].id),
                subject_id=EDITOR,
                role=ACTION_EDIT,
            ),
        )

        all_notes = list(notes.values())
        with _count_queries(service.db) as queries:
            editor_map = await resolve_can_map(
                service.db, NOTE_POLICY, editor, SharingTestNote, all_notes
            )
        assert len(queries) == 4  # 1 batched query per action, never N+1
        assert set(editor_map) == {notes["view_shared"].id, notes["edit_shared"].id}
        assert editor_map[notes["view_shared"].id] == {
            ACTION_VIEW: True,
            ACTION_EDIT: False,
            ACTION_DELETE: False,
            ACTION_SHARE: False,
        }
        assert editor_map[notes["edit_shared"].id] == {
            ACTION_VIEW: True,
            ACTION_EDIT: True,
            ACTION_DELETE: False,
            ACTION_SHARE: False,
        }

        assert await resolve_can(
            service.db, NOTE_POLICY, viewer, SharingTestNote, notes["view_shared"]
        ) == {
            ACTION_VIEW: True,
            ACTION_EDIT: False,
            ACTION_DELETE: False,
            ACTION_SHARE: False,
        }
        assert (
            await resolve_can(service.db, NOTE_POLICY, viewer, SharingTestNote, notes["private"])
            is None
        )

        # Admin bypass resolves all rows with 0 SQL queries.
        with _count_queries(service.db) as admin_queries:
            admin_map = await resolve_can_map(
                service.db, NOTE_POLICY, admin, SharingTestNote, all_notes
            )
        assert len(admin_queries) == 0
        assert set(admin_map) == {n.id for n in all_notes}


async def test_resolve_can_map_respects_custom_share_roles_expiry_and_tenant(db_session):
    await create_note_table(await db_session.connection())
    custom_type = "sharing_test.can_custom"
    custom_roles = {
        "manager": (ACTION_VIEW, ACTION_SHARE),
        "reviewer": (ACTION_VIEW, ACTION_EDIT, "review"),
    }
    policy = OwnedResourcePolicy(
        SharingTestNote.owner_id,
        bypass_perm=None,
        share_exists=share_exists_for(custom_type, SharingTestNote.id, roles=custom_roles),
    )
    registry = ResourceTypeRegistry()
    registry.register(
        ResourceType(custom_type, policy, select_by_id(SharingTestNote), share_roles=custom_roles)
    )
    service = SharingService(db_session, registry, FakeDirectory(OWNER, MANAGER, EDITOR))
    note = SharingTestNote(owner_id=uuid.UUID(OWNER), title="custom-note")
    db_session.add(note)
    await db_session.flush()

    with tenant_context("t1"):
        share = await service.grant(
            ResourcePrincipal(OWNER),
            ShareGrant(
                resource_type=custom_type,
                resource_id=str(note.id),
                subject_id=MANAGER,
                role="manager",
            ),
        )
        await service.grant(
            ResourcePrincipal(OWNER),
            ShareGrant(
                resource_type=custom_type,
                resource_id=str(note.id),
                subject_id=EDITOR,
                role="reviewer",
            ),
        )

        assert await resolve_can(
            db_session,
            policy,
            ResourcePrincipal(MANAGER),
            SharingTestNote,
            note,
            actions=(ACTION_VIEW, ACTION_EDIT, ACTION_SHARE, "review"),
        ) == {ACTION_VIEW: True, ACTION_EDIT: False, ACTION_SHARE: True, "review": False}

        assert await resolve_can(
            db_session,
            policy,
            ResourcePrincipal(EDITOR),
            SharingTestNote,
            note,
            actions=(ACTION_VIEW, ACTION_EDIT, ACTION_SHARE, "review"),
        ) == {ACTION_VIEW: True, ACTION_EDIT: True, ACTION_SHARE: False, "review": True}

    # Different tenant: share does not apply, row is omitted.
    with tenant_context("t2"):
        assert (
            await resolve_can(db_session, policy, ResourcePrincipal(MANAGER), SharingTestNote, note)
            is None
        )

    # Expired share: row is omitted.
    with tenant_context("t1"):
        share.expires_at = utcnow() - timedelta(seconds=1)
        await db_session.flush()
        assert (
            await resolve_can(db_session, policy, ResourcePrincipal(MANAGER), SharingTestNote, note)
            is None
        )
