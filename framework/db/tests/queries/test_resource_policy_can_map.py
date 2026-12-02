"""Batched ``resolve_can_map`` and ``resolve_can`` helpers (GH #1349)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from simple_module_core.access.resources import (
    ACTION_DELETE,
    ACTION_EDIT,
    ACTION_SHARE,
    ACTION_VIEW,
    ResourcePrincipal,
)
from simple_module_db.queries.resource_policy import (
    OwnedResourcePolicy,
    resolve_can,
    resolve_can_map,
)
from sqlalchemy import event
from sqlmodel import Field, SQLModel, exists, select

BYPASS = "canmap.manage"
OWNER = uuid.UUID("00000000-0000-0000-0000-00000000010a")
VIEWER = uuid.UUID("00000000-0000-0000-0000-00000000010b")
EDITOR = uuid.UUID("00000000-0000-0000-0000-00000000010c")
SHARER = uuid.UUID("00000000-0000-0000-0000-00000000010d")
STRANGER = uuid.UUID("00000000-0000-0000-0000-00000000010e")


class CanMapDoc(SQLModel, table=True):
    __tablename__ = "canmap_test_doc"
    __table_args__ = {"extend_existing": True}
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID
    visibility: str = "private"
    title: str = ""


class CanMapShare(SQLModel, table=True):
    __tablename__ = "canmap_test_share"
    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    doc_id: uuid.UUID
    user_id: str
    role: str = ACTION_VIEW


class CompositeKeyModel(SQLModel, table=True):
    __tablename__ = "canmap_composite_key"
    __table_args__ = {"extend_existing": True}
    left_id: int = Field(primary_key=True)
    right_id: int = Field(primary_key=True)


_ROLES_FOR = {
    ACTION_VIEW: (ACTION_VIEW, ACTION_EDIT, ACTION_SHARE),
    ACTION_EDIT: (ACTION_EDIT,),
    ACTION_SHARE: (ACTION_SHARE,),
}


def _share_exists(principal: ResourcePrincipal, action: str):
    roles = _ROLES_FOR.get(action)
    if not roles:
        return None
    return exists(
        select(CanMapShare.id).where(
            CanMapShare.doc_id == CanMapDoc.id,
            CanMapShare.user_id == principal.user_id,
            CanMapShare.role.in_(roles),
        )
    )


POLICY = OwnedResourcePolicy(
    CanMapDoc.owner_id,
    bypass_perm=BYPASS,
    visibility_col=CanMapDoc.visibility,
    share_exists=_share_exists,
)


def _principal(user: uuid.UUID | None, *perms: str, **kwargs) -> ResourcePrincipal:
    return ResourcePrincipal(
        user_id=str(user) if user else None,
        permissions=frozenset(perms),
        **kwargs,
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
async def docs(db_session):
    conn = await db_session.connection()
    for table in (CanMapDoc.__table__, CanMapShare.__table__):
        await conn.run_sync(lambda c, t=table: t.create(c, checkfirst=True))
    rows = {
        "owned": CanMapDoc(owner_id=OWNER, title="owned"),
        "public": CanMapDoc(owner_id=OWNER, visibility="public", title="public"),
        "shared_view": CanMapDoc(owner_id=OWNER, title="shared-view"),
        "shared_edit": CanMapDoc(owner_id=OWNER, title="shared-edit"),
        "shared_share": CanMapDoc(owner_id=OWNER, title="shared-share"),
        "other": CanMapDoc(owner_id=STRANGER, title="other"),
    }
    db_session.add_all(rows.values())
    await db_session.flush()
    db_session.add_all(
        [
            CanMapShare(doc_id=rows["shared_view"].id, user_id=str(VIEWER), role=ACTION_VIEW),
            CanMapShare(doc_id=rows["shared_edit"].id, user_id=str(EDITOR), role=ACTION_EDIT),
            CanMapShare(doc_id=rows["shared_share"].id, user_id=str(SHARER), role=ACTION_SHARE),
            CanMapShare(doc_id=rows["shared_view"].id, user_id=str(EDITOR), role=ACTION_VIEW),
        ]
    )
    await db_session.flush()
    return rows


def _flags(
    *, view: bool = True, edit: bool = False, delete: bool = False, share: bool = False
) -> dict[str, bool]:
    return {ACTION_VIEW: view, ACTION_EDIT: edit, ACTION_DELETE: delete, ACTION_SHARE: share}


async def test_owner_public_bypass_and_unauthorized_rows(db_session, docs):
    all_rows = list(docs.values())
    full = _flags(view=True, edit=True, delete=True, share=True)

    # Owner sees own + public + shared_* (all owned by OWNER), omits STRANGER's private row.
    owner_map = await resolve_can_map(db_session, POLICY, _principal(OWNER), CanMapDoc, all_rows)
    assert docs["other"].id not in owner_map
    assert owner_map[docs["owned"].id] == full

    # Stranger sees only own + public (public is view-only); private rows are omitted.
    stranger_map = await resolve_can_map(
        db_session, POLICY, _principal(STRANGER), CanMapDoc, all_rows
    )
    assert set(stranger_map) == {docs["public"].id, docs["other"].id}
    assert stranger_map[docs["public"].id] == _flags(view=True)
    assert stranger_map[docs["other"].id] == full

    # Bypass admin sees every row with all actions allowed.
    admin_map = await resolve_can_map(
        db_session, POLICY, _principal(STRANGER, BYPASS), CanMapDoc, all_rows
    )
    assert set(admin_map) == {d.id for d in all_rows}
    assert all(all(flags.values()) for flags in admin_map.values())

    # Strict policy (bypass_perm=None): even wildcard sees only owned rows.
    strict = OwnedResourcePolicy(CanMapDoc.owner_id, bypass_perm=None)
    strict_map = await resolve_can_map(
        db_session, strict, _principal(STRANGER, "*"), CanMapDoc, all_rows
    )
    assert set(strict_map) == {docs["other"].id}


async def test_share_grants_and_single_row_resolve_can(db_session, docs):
    all_rows = list(docs.values())

    editor_map = await resolve_can_map(db_session, POLICY, _principal(EDITOR), CanMapDoc, all_rows)
    assert set(editor_map) == {docs["public"].id, docs["shared_view"].id, docs["shared_edit"].id}
    assert editor_map[docs["shared_view"].id] == _flags(view=True)
    assert editor_map[docs["shared_edit"].id] == _flags(view=True, edit=True)

    sharer_can = await resolve_can(
        db_session, POLICY, _principal(SHARER), CanMapDoc, docs["shared_share"]
    )
    assert sharer_can == _flags(view=True, share=True)

    # Unviewable row returns None (404-vs-403 existence-oracle invariant).
    assert (
        await resolve_can(db_session, POLICY, _principal(STRANGER), CanMapDoc, docs["owned"])
        is None
    )
    assert await resolve_can(db_session, POLICY, _principal(OWNER), CanMapDoc, None) is None


async def test_actions_without_view_still_enforces_visibility_and_strict_bool_shape(
    db_session, docs
):
    who = _principal(
        EDITOR,
        roles=frozenset({"editor_role"}),
        tenant_id="tenant-1",
        context={"secret_token": "never-serialize"},
    )
    can_map = await resolve_can_map(
        db_session,
        POLICY,
        who,
        CanMapDoc,
        [docs["owned"], docs["shared_view"], docs["shared_edit"]],
        actions=(ACTION_EDIT, ACTION_DELETE),
    )
    assert set(can_map) == {docs["shared_view"].id, docs["shared_edit"].id}
    assert can_map[docs["shared_view"].id] == {ACTION_EDIT: False, ACTION_DELETE: False}
    assert can_map[docs["shared_edit"].id] == {ACTION_EDIT: True, ACTION_DELETE: False}
    for flags in can_map.values():
        assert set(flags) == {ACTION_EDIT, ACTION_DELETE}
        assert all(type(v) is bool for v in flags.values())
        assert BYPASS not in flags
        assert "editor_role" not in flags
        assert "secret_token" not in flags


async def test_query_counts_no_n_plus_one_and_fast_paths(db_session, docs):
    # Empty rows: 0 queries.
    with _count_queries(db_session) as queries:
        assert await resolve_can_map(db_session, POLICY, _principal(STRANGER), CanMapDoc, []) == {}
    assert len(queries) == 0

    # Fast-path owner on own rows: 0 queries.
    owned_rows = [docs["owned"], docs["public"], docs["shared_view"], docs["shared_edit"]]
    with _count_queries(db_session) as queries:
        owner_map = await resolve_can_map(
            db_session, POLICY, _principal(OWNER), CanMapDoc, owned_rows
        )
    assert len(owner_map) == 4
    assert len(queries) == 0

    # Fast-path bypass admin on all rows: 0 queries.
    all_rows = list(docs.values())
    with _count_queries(db_session) as queries:
        admin_map = await resolve_can_map(
            db_session, POLICY, _principal(STRANGER, BYPASS), CanMapDoc, all_rows
        )
    assert len(admin_map) == len(all_rows)
    assert len(queries) == 0

    # Multiple rows requiring DB fallback: at most 1 batched query per action (no N+1).
    with _count_queries(db_session) as queries:
        editor_map = await resolve_can_map(
            db_session, POLICY, _principal(EDITOR), CanMapDoc, all_rows
        )
    assert len(editor_map) == 3
    assert len(queries) == 4  # 1 view + 1 edit + 1 delete + 1 share

    # All rows unviewable: only 1 query (view), 0 for remaining actions.
    unviewable = [docs["owned"], docs["shared_edit"], docs["shared_share"]]
    with _count_queries(db_session) as queries:
        assert (
            await resolve_can_map(db_session, POLICY, _principal(STRANGER), CanMapDoc, unviewable)
            == {}
        )
    assert len(queries) == 1


@pytest.mark.parametrize("bad_actions", ["view", ("",), ("  ",), (" view ",), (123,)])
async def test_invalid_actions_rejected_even_when_rows_empty(db_session, bad_actions):
    with pytest.raises(ValueError):
        await resolve_can_map(
            db_session, POLICY, _principal(OWNER), CanMapDoc, [], actions=bad_actions
        )


async def test_composite_pk_rejected_and_duplicate_rows_deduped(db_session, docs):
    with pytest.raises(ValueError, match="single-column primary key"):
        await resolve_can_map(db_session, POLICY, _principal(OWNER), CompositeKeyModel, [])

    dup = await resolve_can_map(
        db_session, POLICY, _principal(OWNER), CanMapDoc, [docs["owned"], docs["owned"]]
    )
    assert list(dup) == [docs["owned"].id]
