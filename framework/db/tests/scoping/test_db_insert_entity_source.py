"""``insert().from_select()`` whose source is built from ORM entities reads own rows only."""

from __future__ import annotations

from contextlib import suppress

import pytest
from _core_scope_models import Link, Plain, Tag, _rows, make_strict, plain, seeded, tag
from simple_module_db.scoping.tenancy import TenantIsolationError
from sqlalchemy import Integer, column, delete, insert, literal, select, table

__all__ = ["seeded"]


def _through(source):
    return select(source.c.id + 100, source.c.name)


_TAGS = select(Tag.id + 100, Tag.name)
_ENTITY = select(Tag.id, Tag.name)
_OWN = [(101, "used"), (102, "unused")]
SOURCES = {
    "entity columns": (lambda: _TAGS, _OWN),
    "subquery": (lambda: _through(_ENTITY.subquery()), _OWN),
    "cte": (lambda: _through(_ENTITY.cte("c")), _OWN),
    "union": (lambda: _TAGS.where(Tag.id == 1).union_all(_TAGS.where(Tag.id != 1)), _OWN),
    "join": (
        lambda: select(Link.id + 100, Tag.name).join(Tag, Tag.id == Link.tag_id),
        [(101, "used")],
    ),
    "core select with an entity subquery": (
        lambda: select(plain.c.id + 100, literal("x")).where(plain.c.id.in_(select(Tag.id))),
        [(101, "x")],
    ),
}


async def _copied(session):
    return await _rows(session, select(plain.c.id, plain.c.name).where(plain.c.id > 100))


@pytest.mark.parametrize("target", [plain, Plain], ids=["core", "entity"])
@pytest.mark.parametrize(("make", "expected"), SOURCES.values(), ids=SOURCES)
async def test_entity_source_copies_own_rows(seeded, target, make, expected):
    await seeded.execute(insert(target).from_select(["id", "name"], make()))
    assert await _copied(seeded) == expected


@pytest.mark.parametrize("make", [m for m, _ in SOURCES.values()], ids=SOURCES)
async def test_entity_source_copies_nothing_without_a_tenant(seeded, make):
    """Refused or matched against no tenant, depending on the shape: no row is read."""
    make_strict(seeded)
    with suppress(TenantIsolationError):
        await seeded.execute(insert(plain).from_select(["id", "name"], make()))
    assert await _copied(seeded) == []


async def test_stamped_target_keeps_the_source_filtered(seeded):
    await seeded.execute(insert(tag).from_select(["id", "name"], _TAGS))
    rows = await _rows(seeded, select(tag.c.id, tag.c.name).where(tag.c.id > 100))
    assert rows == _OWN


async def test_all_tenants_copies_every_row(seeded):
    stmt = insert(plain).from_select(["id", "name"], _TAGS).execution_options(all_tenants=True)
    await seeded.execute(stmt)
    assert await _copied(seeded) == [*_OWN, (103, "b-tag")]


async def test_entity_cte_added_to_a_core_source_is_scoped(seeded):
    """The source names the CTE by its name only, so ``add_cte()`` is what brings it in."""
    added = _ENTITY.cte("c")
    source = select(column("id", Integer) + 100, column("name")).select_from(table("c"))
    await seeded.execute(insert(plain).from_select(["id", "name"], source).add_cte(added))
    assert await _copied(seeded) == _OWN


@pytest.mark.parametrize(
    "source",
    [
        select(Tag.id, Tag.name),
        select(Tag.id, Tag.name).join(Link, Link.tag_id == Tag.id, isouter=True),
        select(Tag.id, Tag.name).union_all(select(Tag.id, Tag.name).where(Tag.id < 0)),
    ],
    ids=["entity", "join", "union"],
)
async def test_source_of_bare_entity_columns_copies_own_rows(seeded, source):
    await seeded.execute(delete(plain))
    await seeded.execute(insert(plain).from_select(["id", "name"], source))
    assert await _rows(seeded, select(plain.c.id, plain.c.name)) == [(1, "used"), (2, "unused")]
