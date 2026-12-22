"""Tables a SELECT reads only through its join steps: ``join_from`` and replaced columns.

Each statement selects the other table's columns, or none at all, so nothing
but the step names the scoped table. Tenant B's tag has id 3, like the second
``Plain`` row: it shows up as an extra match when the left side is not scoped.
"""

from __future__ import annotations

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
    link,
    make_strict,
    plain,
    seeded,
    soft,
    tag,
)
from simple_module_db.scoping.tenancy import TenantIsolationError
from simple_module_test.db.database import database_is_postgres
from sqlalchemy import alias, func, select, table, tablesample
from sqlalchemy.orm import aliased

__all__ = ["seeded"]

_EXPECTED = [(INNER, [(1,)]), (LEFT, [(1,), (None,)]), (FULL, [(1,), (3,), (None,)])]
_STEPS = pytest.mark.parametrize(("flags", "expected"), _EXPECTED, ids=["inner", "left", "full"])


def _grouped():
    return tag.outerjoin(link, link.c.tag_id == tag.c.id).self_group()


def _sampled():
    if not database_is_postgres():
        pytest.skip("TABLESAMPLE is Postgres syntax")
    return tablesample(tag, func.bernoulli(100))


LEFTS = {
    "table": lambda: tag,
    "alias": lambda: tag.alias("q"),
    "grouped join": _grouped,
    "sample": _sampled,
    "subquery": lambda: select(tag.c.id).subquery(),
}
_LEFTS = pytest.mark.parametrize("left", LEFTS.values(), ids=LEFTS)


def _column_id(target):
    return target.id if target is Plain else target.c.id


def _id(left):
    return tag.c.id if left.__visit_name__ == "grouping" else left.c.id


@pytest.mark.parametrize("right", [plain, Plain], ids=["core", "entity"])
@_LEFTS
@_STEPS
async def test_left_side_of_join_from_is_scoped(seeded, right, left, flags, expected):
    source = left()
    target_id = _column_id(right)
    stmt = select(target_id).join_from(source, right, target_id == _id(source), **flags)
    assert await _rows(seeded, stmt) == expected


async def test_outerjoin_from_scopes_its_left_side(seeded):
    stmt = select(plain.c.id).outerjoin_from(tag, plain, plain.c.id == tag.c.id)
    assert await _rows(seeded, stmt) == [(1,), (None,)]


async def test_trashed_left_side_is_filtered(seeded):
    stmt = select(plain.c.id).join_from(soft, plain, plain.c.id == soft.c.tag_id)
    assert await _rows(seeded, stmt) == [(1,)]


@_LEFTS
@pytest.mark.parametrize("flags", [INNER, LEFT, FULL], ids=["inner", "left", "full"])
async def test_left_side_fails_closed_without_a_tenant(seeded, left, flags):
    source = left()
    make_strict(seeded)
    stmt = select(plain.c.id).join_from(source, plain, plain.c.id == _id(source), **flags)
    with pytest.raises(TenantIsolationError):
        await seeded.execute(stmt)


async def test_alias_over_a_join_as_left_side_is_refused(seeded):
    joined = alias(_grouped(), "j")
    with pytest.raises(TenantIsolationError, match="over a join"):
        await seeded.execute(select(plain.c.id).join_from(joined, plain, plain.c.id == 1))


async def test_left_side_an_earlier_outer_step_joined_in_keeps_its_padding(seeded):
    """Already filtered in that step's ``ON``: a ``WHERE`` would drop ``plain`` row 3."""
    stmt = (
        select(plain.c.id, link.c.id)
        .outerjoin_from(plain, tag, tag.c.id == plain.c.id)
        .outerjoin_from(tag, link, link.c.tag_id == tag.c.id)
    )
    assert await _rows(seeded, stmt) == [(1, 1), (3, None)]


async def test_grouped_join_as_a_step_target_stays_outer(seeded):
    stmt = select(plain.c.id, tag.c.id).select_from(plain)
    stmt = stmt.outerjoin(_grouped(), tag.c.id == plain.c.id)
    assert await _rows(seeded, stmt) == [(1, 1), (3, None)]


@pytest.mark.parametrize("right", [plain, Plain], ids=["core", "entity"])
@pytest.mark.parametrize("name", [n for n in LEFTS if n != "grouped join"])
@_STEPS
async def test_count_that_replaced_the_columns_is_scoped(seeded, right, name, flags, expected):
    source = LEFTS[name]()
    target_id = _column_id(right)
    stmt = select(source).join(right, target_id == _id(source), **flags)
    assert await _rows(seeded, stmt.with_only_columns(func.count())) == [(len(expected),)]


@pytest.mark.parametrize(("flags", "kept"), [(INNER, 1), (LEFT, 2), (FULL, 3)])
async def test_join_target_is_scoped_after_its_columns_were_replaced(seeded, flags, kept):
    stmt = (
        select(plain.c.id, tag.c.id).select_from(plain).join(tag, tag.c.id == plain.c.id, **flags)
    )
    assert await _rows(seeded, stmt.with_only_columns(func.count())) == [(kept,)]


@pytest.mark.parametrize("entity", [lambda: Tag, lambda: aliased(Tag)], ids=["entity", "aliased"])
async def test_replaced_entity_is_scoped(seeded, entity):
    model = entity()
    stmt = select(model).join(Plain, Plain.id == model.id).with_only_columns(func.count())
    assert await _rows(seeded, stmt) == [(1,)]
    make_strict(seeded)
    with pytest.raises(TenantIsolationError):
        await seeded.execute(stmt)


async def test_replaced_entity_that_a_step_joined_in_keeps_its_padding(seeded):
    stmt = select(Tag, Link).outerjoin(Link, Link.tag_id == Tag.id)
    assert await _rows(seeded, stmt.with_only_columns(func.count())) == [(2,)]


@pytest.mark.parametrize("make", [lambda: select(tag).subquery(), lambda: tag.alias("q")])
async def test_replaced_from_still_named_in_where_is_read_once(seeded, make):
    tags = make()
    stmt = select(tags).join(plain, plain.c.id == tags.c.id).where(tags.c.name != "")
    assert await _rows(seeded, stmt.with_only_columns(func.count())) == [(1,)]


async def test_replaced_column_the_from_does_not_read_adds_no_table(seeded):
    stmt = select(tag.c.id, link.c.id).join(plain, plain.c.id == tag.c.id)
    assert await _rows(seeded, stmt.with_only_columns(plain.c.id)) == [(1,)]


async def test_replaced_row_of_a_table_without_columns_is_read_once(seeded):
    """``table("name")`` declares no column to find it by; it must not crash the step."""
    rows = (await _rows(seeded, select(func.count()).select_from(plain)))[0][0]
    stmt = select(table(plain.name)).join(tag, tag.c.id == 1).with_only_columns(func.count())
    assert await _rows(seeded, stmt) == [(rows,)]


async def test_replaced_alias_over_a_join_the_from_does_not_read_is_not_refused(seeded):
    unread = alias(_grouped(), "j")
    joined = select(plain.c.id, next(iter(unread.c))).join_from(
        plain, soft, soft.c.tag_id == plain.c.id
    )
    stmt = joined.with_only_columns(soft.c.tag_id)
    want = await _rows(
        seeded, select(soft.c.tag_id).join_from(plain, soft, soft.c.tag_id == plain.c.id)
    )
    assert await _rows(seeded, stmt) == want


async def test_replaced_alias_over_a_join_the_from_reads_is_refused(seeded):
    read = alias(_grouped(), "j")
    stmt = select(read).join(plain, plain.c.id == 1).with_only_columns(func.count())
    with pytest.raises(TenantIsolationError, match="over a join"):
        await seeded.execute(stmt)


@pytest.mark.parametrize(
    "flags", [FULL, {"isouter": True, "full": True}], ids=["join", "outerjoin"]
)
async def test_entity_target_of_a_full_step_is_scoped(seeded, flags):
    """``ON`` keeps tenant B's tag from matching; ``WHERE`` keeps it from coming back unmatched."""
    joined = select(Plain.id).join(Tag, Tag.id == Plain.id, **flags)
    assert await _rows(seeded, joined) == [(1,), (3,), (None,)]
    assert await _rows(seeded, joined.with_only_columns(func.count())) == [(3,)]
    named = select(Plain.id, Tag.name).join(Tag, Tag.id == Plain.id, **flags)
    assert await _rows(seeded, named) == [(1, "used"), (3, None), (None, "unused")]
    trashed = select(Soft.id).select_from(Plain).join(Soft, Soft.id == Plain.id + 1, **flags)
    assert await _rows(seeded, trashed) == [(1,), (None,), (None,)]


async def test_entity_target_of_a_full_step_fails_closed_without_a_tenant(seeded):
    make_strict(seeded)
    with pytest.raises(TenantIsolationError):
        await seeded.execute(select(Plain.id).join(Tag, Tag.id == Plain.id, full=True))
