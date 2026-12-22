"""Core tables behind a wrapper (sample, lateral, grouping) are scoped like the plain table."""

from __future__ import annotations

import pytest
from _core_scope_models import Tag, _rows, link, make_strict, plain, seeded, soft, tag
from simple_module_db.scoping.tenancy import TenantIsolationError, all_tenants
from simple_module_test.db.database import database_is_postgres
from sqlalchemy import alias, event, func, lateral, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from sqlalchemy.sql import selectable
from sqlalchemy.sql.functions import FunctionElement

__all__ = ["seeded"]


def _sample(table):
    return table.tablesample(func.bernoulli(100))


def _joined_sample():
    s = _sample(link)
    return select(tag.c.name, func.count(s.c.id)).select_from(
        tag.outerjoin(s, s.c.tag_id == tag.c.id)
    )


def _orm_with_sample():
    s = _sample(link)
    return select(Tag.name, s.c.id).join(s, s.c.tag_id == Tag.id)


GROUPED = {
    "inner": (
        lambda: select(link.c.id).select_from(
            link.join(plain, plain.c.id == link.c.tag_id).self_group()
        ),
        [(1,)],
    ),
    "outer": (
        lambda: (
            select(tag.c.name, func.count(link.c.id))
            .select_from(tag.outerjoin(link, link.c.tag_id == tag.c.id).self_group())
            .group_by(tag.c.name)
        ),
        [("unused", 0), ("used", 1)],
    ),
    "soft delete": (
        lambda: select(soft.c.id).select_from(
            soft.join(plain, plain.c.id == soft.c.tag_id).self_group()
        ),
        [(1,)],
    ),
}

SAMPLED = {
    "sample": (lambda: select(_sample(link).c.id), [(1,)]),
    "sample of alias": (lambda: select(_sample(link.alias("q")).c.id), [(1,)]),
    "count": (lambda: select(func.count()).select_from(_sample(tag)), [(2,)]),
    "in cte": (lambda: select(select(_sample(link)).cte("c").c.id), [(1,)]),
    "outer joined": (
        lambda: _joined_sample().group_by(tag.c.name),
        [("unused", 0), ("used", 1)],
    ),
    "beside an entity": (_orm_with_sample, [("used", 1)]),
    "soft delete": (lambda: select(_sample(soft).c.id), [(1,)]),
}


def _params(shapes):
    return pytest.mark.parametrize(("make", "expected"), shapes.values(), ids=shapes)


@_params(GROUPED)
async def test_grouped_join_is_scoped(seeded, make, expected):
    assert await _rows(seeded, make()) == expected


@pytest.mark.skipif(not database_is_postgres(), reason="TABLESAMPLE is Postgres syntax")
@_params(SAMPLED)
async def test_sample_is_scoped(seeded, make, expected):
    assert await _rows(seeded, make()) == expected


class _CompiledError(Exception):
    pass


async def _compiled(session, stmt) -> str:
    """The Postgres SQL of ``stmt`` as the filter leaves it, on any backend."""

    def run(sync: Session) -> None:
        def capture(state):
            raise _CompiledError(str(state.statement.compile(dialect=postgresql.dialect())))

        # Registered last, so it sees the statement after the framework's hook.
        event.listen(sync, "do_orm_execute", capture)
        try:
            sync.execute(stmt)
        finally:
            event.remove(sync, "do_orm_execute", capture)

    with pytest.raises(_CompiledError) as caught:
        await session.run_sync(run)
    return str(caught.value)


async def test_wrapped_table_gets_the_tenant_predicate(seeded):
    s = _sample(link)
    from_update = update(plain).values(name="x").where(s.c.id == plain.c.id)
    for stmt in [select(lateral(link).c.id), from_update, select(s.c.id)]:
        sql = await _compiled(seeded, stmt)
        assert "tenant_id = " in sql, sql


async def test_sample_beside_an_entity_is_filtered_separately(seeded):
    sql = await _compiled(seeded, _orm_with_sample())
    assert sql.count("tenant_id = ") == 2, sql


@pytest.mark.parametrize("make", [lambda: _sample(link), lambda: link.join(tag, tag.c.id == 1)])
async def test_wrappers_fail_closed_without_a_tenant(seeded, make):
    make_strict(seeded)
    source = make()
    from_obj = source if source.__visit_name__ == "tablesample" else source.self_group()
    with pytest.raises(TenantIsolationError):
        await seeded.execute(select(func.count()).select_from(from_obj))


async def test_alias_over_a_scoped_join_is_refused(seeded):
    joined = alias(link.join(plain, plain.c.id == link.c.tag_id), "j")
    with pytest.raises(TenantIsolationError, match="cscope_link"):
        await seeded.execute(select(func.count()).select_from(joined))
    with pytest.raises(TenantIsolationError, match="cscope_link"):
        await seeded.execute(select(plain.c.id).join(joined, plain.c.id == 1))


async def test_alias_over_a_join_is_left_alone_when_nothing_is_scoped(seeded):
    unscoped = alias(plain.join(plain.alias("p2"), plain.c.id == 1), "j")
    assert "AS j" in await _compiled(seeded, select(func.count()).select_from(unscoped))
    joined = alias(tag.join(plain, plain.c.id == tag.c.id), "j")
    with all_tenants():
        assert "AS j" in await _compiled(seeded, select(func.count()).select_from(joined))


def test_every_sqlalchemy_from_type_is_known():
    """A new FROM type must be classified here before the filter can be trusted with it."""

    def names(cls):
        for sub in cls.__subclasses__():
            if not issubclass(sub, FunctionElement):
                if sub.__module__ == "sqlalchemy.sql.selectable":
                    yield sub.__name__
                yield from names(sub)

    assert set(names(selectable.FromClause)) == {
        "Alias",
        "AliasedReturnsRows",
        "CTE",
        "FromClauseAlias",
        "FromGrouping",
        "Join",
        "Lateral",
        "LateralFromClause",
        "NamedFromClause",
        "NamedFromGrouping",
        "Subquery",
        "TableClause",
        "TableSample",
        "TableValuedAlias",
        "Values",
    }
