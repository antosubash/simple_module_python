"""``.join(aliased(Model), ...)``: the alias gets its own predicate, in its own ``ON``.

A node of tenant A and one of tenant B share a parent id, so a self join that
filters only one of its two sides pairs a row of A with a row of B.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from _models import _tenant_session
from simple_module_db.models.base import create_module_base
from simple_module_db.models.mixins import MultiTenantMixin, SoftDeleteMixin
from simple_module_db.scoping.tenancy import current_tenant_id, tenant_context
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload, relationship, selectinload, subqueryload
from sqlmodel import Field, Relationship

_Base = create_module_base("aliasjoin")


class Node(_Base, MultiTenantMixin, SoftDeleteMixin, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "aliasjoin_node"
    id: int | None = Field(default=None, primary_key=True)
    parent_id: int | None = Field(default=None, foreign_key="aliasjoin_node.id")
    children: list[Node] = Relationship(
        sa_relationship=relationship("Node", viewonly=True, uselist=True)
    )


class Label(_Base, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "aliasjoin_label"
    id: int | None = Field(default=None, primary_key=True)


async def _seed(session: AsyncSession) -> None:
    session.add_all([Label(id=2), Label(id=12)])
    with tenant_context("A"):
        session.add(Node(id=1))
        await session.flush()
        session.add_all([Node(id=2, parent_id=1), Node(id=3, parent_id=1, is_deleted=True)])
        await session.flush()
    with tenant_context("B"):
        session.add(Node(id=11))
        await session.flush()
        session.add_all([Node(id=12, parent_id=1), Node(id=13, parent_id=11)])
        await session.flush()
    await session.commit()


@pytest.fixture
async def nodes() -> AsyncGenerator[AsyncSession, None]:
    async for session in _tenant_session(_Base.metadata, strict=False, seed=_seed):
        token = current_tenant_id.set("A")
        try:
            yield session
        finally:
            current_tenant_id.reset(token)


async def _rows(session: AsyncSession, stmt) -> list[tuple]:
    return sorted((tuple(r) for r in (await session.execute(stmt)).all()), key=repr)


TARGETS = {
    "alias": lambda: aliased(Node),
    "alias of a table alias": lambda: aliased(Node, Node.__table__.alias("n")),
    "subquery": lambda: aliased(Node, select(Node.__table__).subquery()),
    "cte": lambda: aliased(Node, select(Node.__table__).cte("c")),
    "entity subquery": lambda: aliased(Node, select(Node).subquery()),
}
_TARGETS = pytest.mark.parametrize("target", TARGETS.values(), ids=TARGETS)


@_TARGETS
async def test_self_join_pairs_own_rows_only(nodes, target):
    child = target()
    on = child.parent_id == Node.id
    assert await _rows(nodes, select(Node.id, child.id).join(child, on)) == [(1, 2)]
    left = select(Node.id, child.id).outerjoin(child, on)
    assert await _rows(nodes, left) == [(1, 2), (2, None)]
    count = select(func.count()).select_from(Node).join(child, on)
    assert await _rows(nodes, count) == [(1,)]


@_TARGETS
async def test_target_joined_to_another_entity(nodes, target):
    node = target()
    on = node.id == Label.id
    assert await _rows(nodes, select(Label.id).join(node, on)) == [(2,)]
    assert await _rows(nodes, select(Label.id, node.id).outerjoin(node, on)) == [(12, None), (2, 2)]
    full = select(Label.id, node.id).join(node, on, full=True)
    assert await _rows(nodes, full) == [(12, None), (2, 2), (None, 1)]


async def test_each_tenant_gets_its_own_rows_from_a_cached_statement(nodes):
    child = aliased(Node)
    for tenant, expected in [("A", [(1, 2)]), ("B", [(11, 13)]), ("A", [(1, 2)])]:
        with tenant_context(tenant):
            stmt = select(Node.id, child.id).join(child, child.parent_id == Node.id)
            assert await _rows(nodes, stmt) == expected


async def test_relationship_to_the_same_model(nodes):
    child = aliased(Node)
    stmt = select(Node.id, child.id).join(Node.children.of_type(child))
    assert await _rows(nodes, stmt) == [(1, 2)]
    for load in (joinedload, selectinload, subqueryload):
        nodes.expunge_all()
        loaded = (await nodes.execute(select(Node).options(load(Node.children)))).unique()
        found = {n.id: [c.id for c in n.children] for n in loaded.scalars()}
        assert found == {1: [2], 2: []}, load.__name__


async def test_bypass_reads_every_row(nodes):
    child = aliased(Node)
    stmt = select(func.count()).select_from(Node).join(child, child.parent_id == Node.id)
    assert await _rows(nodes, stmt.execution_options(all_tenants=True)) == [(3,)]
    both = stmt.execution_options(all_tenants=True, include_deleted=True)
    assert await _rows(nodes, both) == [(4,)]
