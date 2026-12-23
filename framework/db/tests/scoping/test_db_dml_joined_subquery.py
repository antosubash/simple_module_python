"""UPDATE / DELETE statements that join in a subquery or CTE named only by its columns.

``update(plain).values(name=sq.c.name).where(sq.c.id == plain.c.id)``: the
SELECT inside ``sq`` is scoped like any other. Tenant B's tag has id 3, like
the second ``Plain`` row, so an unscoped ``sq`` writes ``b-tag`` into it.
"""

from __future__ import annotations

from contextlib import suppress

import pytest
from _core_scope_models import Link, Plain, Tag, _rows, link, make_strict, plain, seeded, tag
from simple_module_db.scoping.tenancy import TenantIsolationError
from simple_module_test.db.database import database_is_postgres
from sqlalchemy import String, cast, delete, func, insert, select, update
from sqlalchemy.orm import aliased

__all__ = ["seeded"]

SOURCES = {
    "subquery": lambda: select(tag.c.id, tag.c.name).subquery(),
    "alias of a subquery": lambda: select(tag.c.id, tag.c.name).subquery().alias("z"),
    "cte": lambda: select(tag.c.id, tag.c.name).cte("c"),
    "nested subquery": lambda: _nested(select(tag).subquery()),
    "entity subquery": lambda: select(Tag.id, Tag.name).subquery(),
    "entity cte": lambda: select(Tag.id, Tag.name).cte("c"),
}
_CORE = [name for name in SOURCES if not name.startswith("entity")]
_TARGETS = pytest.mark.parametrize("target", [plain, Plain], ids=["core", "entity"])


def _nested(inner):
    return select(inner.c.id, inner.c.name).subquery()


def _id(target):
    return target.id if target is Plain else target.c.id


async def _names(session):
    return await _rows(session, select(plain.c.id, plain.c.name))


@_TARGETS
@pytest.mark.parametrize("source", SOURCES.values(), ids=SOURCES)
async def test_update_reads_only_own_rows(seeded, target, source):
    sq = source()
    await seeded.execute(update(target).values(name=sq.c.name).where(sq.c.id == _id(target)))
    assert await _names(seeded) == [(1, "used"), (3, "p3")]


@pytest.mark.skipif(not database_is_postgres(), reason="SQLite has no DELETE ... USING")
@_TARGETS
@pytest.mark.parametrize("source", SOURCES.values(), ids=SOURCES)
async def test_delete_reads_only_own_rows(seeded, target, source):
    sq = source()
    await seeded.execute(delete(target).where(sq.c.id == _id(target)))
    assert await _names(seeded) == [(3, "p3")]


@pytest.mark.filterwarnings("ignore:UPDATE statement has a cartesian product")
@_TARGETS
@pytest.mark.parametrize("counted", [link, Link], ids=["core", "entity"])
async def test_subquery_named_only_in_set_is_scoped(seeded, target, counted):
    n = select(func.count(counted.id if counted is Link else counted.c.id).label("n")).subquery()
    await seeded.execute(update(target).values(name=cast(n.c.n, String)))
    assert await _names(seeded) == [(1, "1"), (3, "1")]


async def test_scoped_target_and_ordered_values(seeded):
    links = select(link.c.tag_id, link.c.article_id).subquery()
    stmt = update(tag).ordered_values((tag.c.name, cast(links.c.article_id, String)))
    await seeded.execute(stmt.where(links.c.tag_id == tag.c.id, links.c.article_id > 0))
    assert await _rows(seeded, select(tag.c.id, tag.c.name)) == [(1, "1"), (2, "unused")]


@pytest.mark.parametrize("make", [SOURCES["subquery"], SOURCES["cte"]], ids=["subquery", "cte"])
async def test_source_named_again_in_a_nested_select_is_scoped_there_too(seeded, make):
    """The join condition comes first, so its columns are met before the nested SELECT."""
    sq = make()
    nested = plain.c.id.in_(select(sq.c.id))
    await seeded.execute(update(plain).values(name="x").where(sq.c.id == plain.c.id, nested))
    assert await _names(seeded) == [(1, "x"), (3, "p3")]


async def test_unscoped_source_is_left_alone(seeded):
    other = select(plain.c.id, func.upper(plain.c.name).label("name")).subquery()
    stmt = update(plain).values(name=other.c.name).where(other.c.id == plain.c.id)
    await seeded.execute(stmt)
    assert await _names(seeded) == [(1, "P1"), (3, "P3")]


async def test_all_tenants_reads_every_row(seeded):
    sq = SOURCES["subquery"]()
    stmt = update(plain).values(name=sq.c.name).where(sq.c.id == plain.c.id)
    await seeded.execute(stmt.execution_options(all_tenants=True))
    assert await _names(seeded) == [(1, "used"), (3, "b-tag")]


@_TARGETS
@pytest.mark.parametrize("name", _CORE)
async def test_core_source_fails_closed_without_a_tenant(seeded, target, name):
    make_strict(seeded)
    sq = SOURCES[name]()
    with pytest.raises(TenantIsolationError):
        await seeded.execute(update(target).values(name=sq.c.name).where(sq.c.id == _id(target)))


@_TARGETS
@pytest.mark.parametrize("name", [n for n in SOURCES if n not in _CORE])
async def test_entity_source_writes_nothing_without_a_tenant(seeded, target, name):
    """Refused or matched against no tenant, depending on the shape: no row is read."""
    make_strict(seeded)
    sq = SOURCES[name]()
    with suppress(TenantIsolationError):
        await seeded.execute(update(target).values(name=sq.c.name).where(sq.c.id == _id(target)))
    assert await _names(seeded) == [(1, "p1"), (3, "p3")]


async def test_annotated_column_of_the_source_is_scoped(seeded):
    """A column carrying annotations is not the one its subquery lists, but still its column."""
    sq = SOURCES["subquery"]()
    name, key = sq.c.name._annotate({"x": 1}), sq.c.id._annotate({"x": 1})
    await seeded.execute(update(plain).values(name=name).where(key == plain.c.id))
    assert await _names(seeded) == [(1, "used"), (3, "p3")]


@pytest.mark.skipif(not database_is_postgres(), reason="SQLite has no DML in a CTE")
@_TARGETS
async def test_dml_cte_named_only_by_its_columns_is_scoped(seeded, target):
    changed = update(tag).values(name="y").returning(tag.c.id, tag.c.name).cte("c")
    stmt = update(target).values(name=changed.c.name).where(changed.c.id == _id(target))
    await seeded.execute(stmt)
    assert await _names(seeded) == [(1, "y"), (3, "p3")]
    every = select(tag.c.id, tag.c.name)
    assert await _rows(seeded, every, all_tenants=True) == [(1, "y"), (2, "y"), (3, "b-tag")]


async def test_insert_cte_into_a_scoped_table_is_refused(seeded):
    added = insert(tag).values(id=9, name="n", tenant_id="B").returning(tag.c.id).cte("c")
    with pytest.raises(TenantIsolationError, match="INSERT"):
        await seeded.execute(update(plain).values(name="x").where(added.c.id == plain.c.id))


@_TARGETS
async def test_entity_over_an_unscopable_subquery_inside_the_source_is_refused(seeded, target):
    latest = select(tag.c.id, func.max(tag.c.name).over().label("name"), tag.c.tenant_id)
    entity = aliased(Tag, latest.subquery())
    sq = select(entity.id, entity.name).subquery()
    with pytest.raises(TenantIsolationError, match="aliased"):
        await seeded.execute(update(target).values(name=sq.c.name).where(sq.c.id == _id(target)))
