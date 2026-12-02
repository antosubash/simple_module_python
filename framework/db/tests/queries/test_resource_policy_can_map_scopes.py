"""Scope enforcement and chunking tests for ``resolve_can_map`` / ``resolve_can`` (GH #1349)."""

from __future__ import annotations

import uuid

import pytest
import simple_module_db.queries._resource_can as resource_can_mod
from simple_module_core.access.resources import ACTION_EDIT, ACTION_VIEW, ResourcePrincipal
from simple_module_core.access.user_directory import chunked as real_chunked
from simple_module_db.engine.query_stats import install_query_stats, track_queries
from simple_module_db.models.mixins import MultiTenantMixin, SoftDeleteMixin
from simple_module_db.queries.resource_policy import (
    OwnedResourcePolicy,
    resolve_can,
    resolve_can_map,
)
from simple_module_db.scoping.tenancy import all_tenants, tenant_context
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
    for table in (ScopedDoc.__table__, ScopedShare.__table__):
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

    # Inside all_tenants(): both tenants' active rows are included, soft-deleted still omitted.
    with all_tenants():
        cross_map = await resolve_can_map(db_session, SCOPED_POLICY, owner, ScopedDoc, all_rows)
        assert set(cross_map) == {t1_active.id, t2_other.id}


async def test_fallback_queries_chunk_at_boundary(db_session, scoped_tables, monkeypatch):
    monkeypatch.setattr(resource_can_mod, "chunked", lambda items: real_chunked(items, size=2))

    with tenant_context("t1"):
        rows = [ScopedDoc(owner_id=OWNER) for _ in range(3)]
        db_session.add_all(rows)
        await db_session.flush()
        db_session.add_all(
            [
                ScopedShare(doc_id=rows[0].id, user_id=str(EDITOR), role=ACTION_VIEW),
                ScopedShare(doc_id=rows[1].id, user_id=str(EDITOR), role=ACTION_EDIT),
                ScopedShare(doc_id=rows[2].id, user_id=str(EDITOR), role=ACTION_EDIT),
            ]
        )
        await db_session.flush()

        editor = ResourcePrincipal(str(EDITOR))
        actions = (ACTION_VIEW, ACTION_EDIT)

        # Exactly at chunk boundary (2 rows): 1 view + 1 edit = 2 queries.
        with track_queries() as boundary_stats:
            at_limit = await resolve_can_map(
                db_session, SCOPED_POLICY, editor, ScopedDoc, rows[:2], actions=actions
            )
        assert boundary_stats.count == 2
        assert at_limit == {
            rows[0].id: {ACTION_VIEW: True, ACTION_EDIT: False},
            rows[1].id: {ACTION_VIEW: True, ACTION_EDIT: True},
        }

        # One row above chunk boundary (3 rows): 2 view + 2 edit = 4 queries.
        with track_queries() as over_stats:
            over_limit = await resolve_can_map(
                db_session, SCOPED_POLICY, editor, ScopedDoc, rows, actions=actions
            )
        assert over_stats.count == 4
        assert over_limit == {
            rows[0].id: {ACTION_VIEW: True, ACTION_EDIT: False},
            rows[1].id: {ACTION_VIEW: True, ACTION_EDIT: True},
            rows[2].id: {ACTION_VIEW: True, ACTION_EDIT: True},
        }
