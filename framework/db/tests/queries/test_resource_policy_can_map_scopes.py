"""Scope, deferred-column, and chunking tests for ``resolve_can_map`` (GH #1349)."""

from __future__ import annotations

import uuid
from contextvars import ContextVar

import pytest
import simple_module_db as db
from simple_module_core.access.resources import ACTION_EDIT, ACTION_VIEW, ResourcePrincipal
from simple_module_core.access.user_directory import GET_MANY_CHUNK
from simple_module_db.engine.query_stats import install_query_stats, track_queries
from simple_module_db.models.mixins import MultiTenantMixin, SoftDeleteMixin
from simple_module_db.queries.resource_policy import (
    OwnedResourcePolicy,
    resolve_can,
    resolve_can_map,
)
from simple_module_db.scoping import scopes
from simple_module_db.scoping.tenancy import all_tenants, no_tenant, tenant_context
from sqlalchemy.orm import load_only
from sqlmodel import Field, SQLModel, exists, select

BYPASS = "canmap_scope.manage"
OWNER = uuid.UUID("00000000-0000-0000-0000-00000000020a")
EDITOR = uuid.UUID("00000000-0000-0000-0000-00000000020b")
ADMIN = uuid.UUID("00000000-0000-0000-0000-00000000020c")


class ScopedDoc(MultiTenantMixin, SoftDeleteMixin, SQLModel, table=True):
    __tablename__ = "canmap_scoped_doc"
    __table_args__ = {"extend_existing": True}
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID
    visibility: str = "private"


class ScopedShare(SQLModel, table=True):
    __tablename__ = "canmap_scoped_share"
    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    doc_id: uuid.UUID
    user_id: str
    role: str = ACTION_VIEW


class WorkspaceScopedMixin(SQLModel):
    workspace_id: str = Field(default="w1", nullable=False)


class WorkspaceDoc(WorkspaceScopedMixin, MultiTenantMixin, SQLModel, table=True):
    __tablename__ = "canmap_ws_doc"
    __table_args__ = {"extend_existing": True}
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID


def _share_exists(principal: ResourcePrincipal, action: str):
    if action not in (ACTION_VIEW, ACTION_EDIT):
        return None
    roles = (ACTION_VIEW, ACTION_EDIT) if action == ACTION_VIEW else (ACTION_EDIT,)
    return exists(
        select(ScopedShare.id).where(
            ScopedShare.doc_id == ScopedDoc.id,
            ScopedShare.user_id == principal.user_id,
            ScopedShare.role.in_(roles),
        )
    )


SCOPED_POLICY = OwnedResourcePolicy(
    ScopedDoc.owner_id,
    bypass_perm=BYPASS,
    visibility_col=ScopedDoc.visibility,
    share_exists=_share_exists,
)


@pytest.fixture
async def scoped_tables(db_session, engine):
    install_query_stats(engine)
    conn = await db_session.connection()
    for table in (ScopedDoc.__table__, ScopedShare.__table__, WorkspaceDoc.__table__):
        await conn.run_sync(lambda c, t=table: t.create(c, checkfirst=True))


async def test_fast_path_enforces_tenant_and_soft_delete_scopes(db_session, scoped_tables):
    with tenant_context("t1"):
        t1_active = ScopedDoc(owner_id=OWNER, visibility="public")
        t1_deleted = ScopedDoc(owner_id=OWNER, visibility="public", is_deleted=True)
        db_session.add_all([t1_active, t1_deleted])
        await db_session.flush()
    with tenant_context("t2"):
        t2_other = ScopedDoc(owner_id=OWNER, visibility="public")
        db_session.add(t2_other)
        await db_session.flush()

    owner = ResourcePrincipal(str(OWNER))
    admin = ResourcePrincipal(str(ADMIN), frozenset({BYPASS}))
    all_rows = [t1_active, t1_deleted, t2_other]

    # Inside t1: cross-tenant and soft-deleted rows are omitted even for owner/bypass admin.
    with tenant_context("t1"):
        with track_queries() as stats:
            owner_map = await resolve_can_map(db_session, SCOPED_POLICY, owner, ScopedDoc, all_rows)
            admin_map = await resolve_can_map(db_session, SCOPED_POLICY, admin, ScopedDoc, all_rows)
        assert stats.count == 0
        assert set(owner_map) == {t1_active.id}
        assert set(admin_map) == {t1_active.id}
        assert await resolve_can(db_session, SCOPED_POLICY, owner, ScopedDoc, t2_other) is None
        assert await resolve_can(db_session, SCOPED_POLICY, admin, ScopedDoc, t1_deleted) is None
        # NULL soft-delete flag is excluded (matches SQL ``is_deleted IS FALSE``).
        null_flag = ScopedDoc(owner_id=OWNER, visibility="public")
        null_flag.tenant_id = "t1"
        null_flag.is_deleted = None  # type: ignore[assignment]
        assert await resolve_can(db_session, SCOPED_POLICY, owner, ScopedDoc, null_flag) is None

    # Inside all_tenants(): both tenants' active rows are included, soft-deleted still omitted.
    with all_tenants():
        cross_map = await resolve_can_map(db_session, SCOPED_POLICY, owner, ScopedDoc, all_rows)
        assert set(cross_map) == {t1_active.id, t2_other.id}


async def test_single_tenant_unbound_context_keeps_persisted_rows(db_session, scoped_tables):
    doc = ScopedDoc(owner_id=OWNER)
    db_session.add(doc)
    await db_session.flush()

    owner = ResourcePrincipal(str(OWNER))
    with no_tenant():
        with track_queries() as stats:
            can_map = await resolve_can_map(
                db_session,
                SCOPED_POLICY,
                owner,
                ScopedDoc,
                [doc],
                actions=(ACTION_VIEW, ACTION_EDIT),
            )
            single = await resolve_can(
                db_session, SCOPED_POLICY, owner, ScopedDoc, doc, actions=(ACTION_VIEW, ACTION_EDIT)
            )
        assert stats.count == 0
        assert can_map == {doc.id: {ACTION_VIEW: True, ACTION_EDIT: True}}
        assert single == {ACTION_VIEW: True, ACTION_EDIT: True}


async def test_deferred_columns_fall_back_to_scoped_sql(db_session, scoped_tables):
    with tenant_context("t1"):
        active = ScopedDoc(owner_id=OWNER)
        deleted = ScopedDoc(owner_id=OWNER, is_deleted=True)
        db_session.add_all([active, deleted])
        await db_session.flush()
    with tenant_context("t2"):
        other = ScopedDoc(owner_id=OWNER)
        db_session.add(other)
        await db_session.flush()

    db_session.expire_all()
    with all_tenants():
        deferred_rows = (
            (
                await db_session.execute(
                    select(ScopedDoc)
                    .options(load_only(ScopedDoc.id))
                    .execution_options(include_deleted=True)
                )
            )
            .scalars()
            .all()
        )

    owner = ResourcePrincipal(str(OWNER))
    active_id = active.id
    with tenant_context("t1"):
        can_map = await resolve_can_map(
            db_session,
            SCOPED_POLICY,
            owner,
            ScopedDoc,
            deferred_rows,
            actions=(ACTION_VIEW, ACTION_EDIT),
        )
        assert can_map == {active_id: {ACTION_VIEW: True, ACTION_EDIT: True}}

    # Expired instances (even PK attribute unloaded) also resolve via identity + batched SQL.
    db_session.expire_all()
    with tenant_context("t1"):
        expired_map = await resolve_can_map(
            db_session,
            SCOPED_POLICY,
            owner,
            ScopedDoc,
            [active, deleted, other],
            actions=(ACTION_VIEW, ACTION_EDIT),
        )
        assert expired_map == {active_id: {ACTION_VIEW: True, ACTION_EDIT: True}}


async def test_custom_registered_scope_enforced_via_sql(db_session, scoped_tables, monkeypatch):
    ws_var: ContextVar[str | None] = ContextVar("canmap_test_ws", default=None)
    monkeypatch.setattr(scopes, "_scopes", dict(scopes._scopes))
    db.register_scope(
        db.ScopeFilter(
            name="canmap_ws",
            applies_to=WorkspaceScopedMixin,
            criteria=lambda cls, ctx: cls.workspace_id == ctx,
            context=ws_var,
            bypass_option="all_canmap_ws",
            fail_closed=True,
            column="workspace_id",
        )
    )
    policy = OwnedResourcePolicy(WorkspaceDoc.owner_id, bypass_perm=BYPASS)
    owner = ResourcePrincipal(str(OWNER))

    tok1 = ws_var.set("w1")
    try:
        with tenant_context("t1"):
            w1_doc = WorkspaceDoc(owner_id=OWNER, workspace_id="w1")
            db_session.add(w1_doc)
            await db_session.flush()
            assert await resolve_can(db_session, policy, owner, WorkspaceDoc, w1_doc) is not None
    finally:
        ws_var.reset(tok1)

    tok2 = ws_var.set("w2")
    try:
        with tenant_context("t1"):
            assert await resolve_can(db_session, policy, owner, WorkspaceDoc, w1_doc) is None
    finally:
        ws_var.reset(tok2)


async def test_fallback_queries_chunk_at_real_get_many_chunk_boundary(db_session, scoped_tables):
    with tenant_context("t1"):
        rows = [ScopedDoc(owner_id=OWNER) for _ in range(GET_MANY_CHUNK + 1)]
        db_session.add_all(rows)
        await db_session.flush()
        db_session.add_all(
            [
                ScopedShare(doc_id=rows[0].id, user_id=str(EDITOR), role=ACTION_VIEW),
                ScopedShare(doc_id=rows[-1].id, user_id=str(EDITOR), role=ACTION_EDIT),
            ]
        )
        await db_session.flush()

        editor = ResourcePrincipal(str(EDITOR))
        actions = (ACTION_VIEW, ACTION_EDIT)

        # Exactly at GET_MANY_CHUNK: 1 view query + 1 edit query = 2 queries.
        with track_queries() as boundary_stats:
            at_limit = await resolve_can_map(
                db_session, SCOPED_POLICY, editor, ScopedDoc, rows[:GET_MANY_CHUNK], actions=actions
            )
        assert boundary_stats.count == 2
        assert at_limit == {rows[0].id: {ACTION_VIEW: True, ACTION_EDIT: False}}

        # One row above GET_MANY_CHUNK: 2 view queries + 1 edit query (2 visible rows) = 3 queries.
        with track_queries() as over_stats:
            over_limit = await resolve_can_map(
                db_session, SCOPED_POLICY, editor, ScopedDoc, rows, actions=actions
            )
        assert over_stats.count == 3
        assert over_limit == {
            rows[0].id: {ACTION_VIEW: True, ACTION_EDIT: False},
            rows[-1].id: {ACTION_VIEW: True, ACTION_EDIT: True},
        }
