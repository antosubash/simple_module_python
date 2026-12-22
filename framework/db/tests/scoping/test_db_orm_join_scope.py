"""``select_from(orm.join(A, B))``: entities that only the join names are scoped.

Loader criteria reach the entities a statement selects. One that sits only in
an explicit ``orm.join()`` gets its predicates where a Core table would: in
``ON`` on a nullable side, so that outer joins keep their padding.

Tenant A has tags 1 and 2 and one link to tag 1; tenant B has tag 3 and three
links to tag 1. ``Plain`` has rows 1 and 3.
"""

from __future__ import annotations

from contextlib import suppress

import pytest
from _core_scope_models import (
    FULL,
    INNER,
    LEFT,
    Link,
    Plain,
    Soft,
    Tag,
    _rows,
    make_strict,
    plain,
    seeded,
)
from simple_module_db.scoping.tenancy import TenantIsolationError
from sqlalchemy import exists, func, select, update
from sqlalchemy.orm import aliased, join, outerjoin

__all__ = ["seeded"]


def _plain_tag(tag, **flags):
    return join(Plain, tag, tag.id == Plain.id, **flags)


def _tag_plain(tag, **flags):
    return join(tag, Plain, tag.id == Plain.id, **flags)


def _nested(tag, **flags):
    """``plain JOIN (tag LEFT JOIN link)``."""
    right = outerjoin(tag, Link, Link.tag_id == tag.id)
    return join(Plain, right, tag.id == Plain.id, **flags)


def _chained(tag, **flags):
    """``(plain JOIN tag) LEFT JOIN link``."""
    return outerjoin(_plain_tag(tag, **flags), Link, Link.tag_id == tag.id)


PLAIN_FIRST = [(INNER, [(1,)]), (LEFT, [(1,), (3,)]), (FULL, [(1,), (3,), (None,)])]
TAG_FIRST = [(INNER, [(1,)]), (LEFT, [(1,), (None,)]), (FULL, [(1,), (3,), (None,)])]
CASES = [
    pytest.param(make, flags, expected, id=f"{make.__name__.strip('_')}-{how}")
    for make, rows in [
        (_plain_tag, PLAIN_FIRST),
        (_tag_plain, TAG_FIRST),
        (_nested, PLAIN_FIRST),
        (_chained, PLAIN_FIRST),
    ]
    for how, (flags, expected) in zip(("inner", "left", "full"), rows, strict=True)
]
_CASES = pytest.mark.parametrize(("make", "flags", "expected"), CASES)
_TAGS = pytest.mark.parametrize("tag", [lambda: Tag, lambda: aliased(Tag)], ids=["tag", "alias"])


@_CASES
@_TAGS
async def test_unnamed_entity_is_scoped(seeded, make, flags, expected, tag):
    stmt = select(Plain.id).select_from(make(tag(), **flags))
    assert await _rows(seeded, stmt) == expected


@_CASES
async def test_count_over_the_join(seeded, make, flags, expected):
    joined = make(Tag, **flags)
    for source in (joined, joined.self_group()):
        stmt = select(func.count()).select_from(source)
        assert await _rows(seeded, stmt) == [(len(expected),)]


@_CASES
async def test_join_without_a_tenant_reads_no_tenant_row(seeded, make, flags, expected):
    make_strict(seeded)
    with pytest.raises(TenantIsolationError):
        await seeded.execute(select(func.count()).select_from(make(Tag, **flags)))


async def test_both_entities_unnamed(seeded):
    joined = join(Tag, Link, Link.tag_id == Tag.id)
    assert await _rows(seeded, select(func.count()).select_from(joined)) == [(1,)]
    assert await _rows(seeded, select(Tag.name).select_from(joined)) == [("used",)]


async def test_trashed_rows_of_an_unnamed_entity_are_filtered(seeded):
    joined = outerjoin(Plain, Soft, Soft.tag_id == Plain.id)
    assert await _rows(
        seeded, select(Plain.id, func.count()).select_from(joined).group_by(Plain.id)
    ) == [
        (1, 1),
        (3, 1),
    ]


async def test_join_in_a_nested_select_and_an_update(seeded):
    joined = join(Tag, Plain, Plain.id == Tag.id)
    ids = select(Plain.id).select_from(joined)
    assert await _rows(seeded, select(plain.c.id).where(plain.c.id.in_(ids))) == [(1,)]
    found = exists(select(Link.id).select_from(join(Link, Tag, Tag.id == Link.tag_id)))
    assert await _rows(seeded, select(plain.c.id).where(found, plain.c.id == 1)) == [(1,)]
    await seeded.execute(update(plain).values(name="x").where(plain.c.id.in_(ids)))
    assert await _rows(seeded, select(plain.c.name)) == [("p3",), ("x",)]


async def test_join_as_the_side_of_a_step(seeded):
    joined = join(Tag, Link, Link.tag_id == Tag.id)
    target = select(plain.c.id).outerjoin(joined, Tag.id == plain.c.id)
    assert await _rows(seeded, target) == [(1,), (3,)]
    left = select(plain.c.id).join_from(joined, plain, plain.c.id == Tag.id)
    assert await _rows(seeded, left) == [(1,)]


async def test_all_tenants_reads_every_row(seeded):
    stmt = select(func.count()).select_from(join(Tag, Link, Link.tag_id == Tag.id))
    assert await _rows(seeded, stmt, all_tenants=True) == [(4,)]


async def test_named_entities_never_leak_with_or_without_a_tenant(seeded):
    """A selected entity also gets loader criteria in ``WHERE``, which drop its padding."""
    joined = outerjoin(Tag, Link, Link.tag_id == Tag.id)
    stmt = select(Tag.name, Link.id).select_from(joined)
    assert await _rows(seeded, stmt) == [("used", 1)]
    make_strict(seeded)
    rows = []
    with suppress(TenantIsolationError):
        rows = await _rows(seeded, stmt)
    assert rows == []


ENTITY_SUBQUERIES = {
    "core subquery": lambda: aliased(Tag, select(Tag.__table__).subquery()),
    "core cte": lambda: aliased(Tag, select(Tag.__table__).cte("c")),
    "entity subquery": lambda: aliased(Tag, select(Tag).subquery()),
}
_ENTITY_SUBQUERIES = pytest.mark.parametrize(
    "tag", ENTITY_SUBQUERIES.values(), ids=ENTITY_SUBQUERIES
)


@_CASES
@_ENTITY_SUBQUERIES
async def test_entity_over_a_subquery_is_scoped(seeded, make, flags, expected, tag):
    stmt = select(Plain.id).select_from(make(tag(), **flags))
    assert await _rows(seeded, stmt) == expected
    make_strict(seeded)
    with pytest.raises(TenantIsolationError):
        await seeded.execute(stmt)


@_ENTITY_SUBQUERIES
async def test_replaced_entity_over_a_subquery_is_scoped(seeded, tag):
    entity = tag()
    stmt = select(entity).join(Plain, Plain.id == entity.id).with_only_columns(func.count())
    assert await _rows(seeded, stmt) == [(1,)]


async def test_entity_over_a_subquery_without_the_scope_column_is_refused(seeded):
    ids = aliased(Tag, select(Tag.__table__.c.id).subquery())
    stmt = select(func.count()).select_from(_plain_tag(ids))
    with pytest.raises(TenantIsolationError, match="no column to scope it by"):
        await seeded.execute(stmt)
    assert await _rows(seeded, stmt, all_tenants=True) == [(2,)]
