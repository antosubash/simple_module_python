"""Core tables behind a wrapper (sample, lateral, grouping) are scoped like the plain table."""

from __future__ import annotations

import pytest
from _core_scope_models import Link, Tag, _rows, link, make_strict, plain, seeded, soft, tag
from simple_module_db.scoping.tenancy import TenantIsolationError, all_tenants
from simple_module_test.db.database import database_is_postgres
from sqlalchemy import (
    Text,
    alias,
    cast,
    event,
    exists,
    func,
    lateral,
    select,
    tablesample,
    text,
    update,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm import join as orm_join
from sqlalchemy.sql import selectable
from sqlalchemy.sql.functions import FunctionElement

__all__ = ["seeded"]


def _sample(table):
    return tablesample(table, func.bernoulli(100))


def _joined_sample():
    s = _sample(link)
    return select(tag.c.name, func.count(s.c.id)).select_from(
        tag.outerjoin(s, s.c.tag_id == tag.c.id)
    )


def _orm_with_sample():
    s = _sample(link)
    return select(Tag.name, s.c.id).join(s, s.c.tag_id == Tag.id)


def _orm_where(source):
    """``source`` is read only through the ``WHERE`` of a select of entities."""
    return select(Tag.id).where(source.c.tag_id == Tag.id)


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
    "of a model": (lambda: select(_sample(Link).c.id), [(1,)]),
    "of an aliased model": (lambda: select(_sample(aliased(Link)).c.id), [(1,)]),
    "in an entity's where": (lambda: _orm_where(_sample(link)), [(1,)]),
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


@pytest.mark.parametrize("wrap", ["subquery", "cte", "alias of a subquery"])
async def test_subquery_read_only_through_an_entity_where_is_scoped(seeded, wrap):
    inner = select(link.c.tag_id, link.c.article_id)
    source = inner.cte() if wrap == "cte" else inner.subquery()
    source = source.alias("z") if wrap.startswith("alias") else source
    assert await _rows(seeded, _orm_where(source)) == [(1,)]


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
    whole_row = select(Tag.id).where(cast(func.row_to_json(link.table_valued()), Text) != "")
    of_model = select(_sample(Link).c.id)
    for stmt in [select(lateral(link).c.id), from_update, select(s.c.id), of_model]:
        sql = await _compiled(seeded, stmt)
        assert "tenant_id = " in sql, sql
    # The entity's own predicate comes from loader criteria, added when it compiles.
    for stmt in [whole_row, _orm_where(s)]:
        sql = await _compiled(seeded, stmt)
        assert sql.count("tenant_id = ") == 2, sql


async def test_sample_beside_an_entity_is_filtered_separately(seeded):
    sql = await _compiled(seeded, _orm_with_sample())
    assert sql.count("tenant_id = ") == 2, sql


@pytest.mark.parametrize(
    "make", [lambda: _sample(link), lambda: link.join(tag, tag.c.id == 1).self_group()]
)
async def test_wrappers_fail_closed_without_a_tenant(seeded, make):
    make_strict(seeded)
    from_obj = make()
    with pytest.raises(TenantIsolationError):
        await seeded.execute(select(func.count()).select_from(from_obj))


async def test_alias_over_a_scoped_join_is_refused(seeded):
    joined = alias(link.join(plain, plain.c.id == link.c.tag_id), "j")
    with pytest.raises(TenantIsolationError, match="cscope_link"):
        await seeded.execute(select(func.count()).select_from(joined))
    with pytest.raises(TenantIsolationError, match="cscope_link"):
        await seeded.execute(select(plain.c.id).join(joined, plain.c.id == 1))


async def test_alias_over_a_join_of_models_is_refused(seeded):
    joined = alias(orm_join(Tag, Link, Link.tag_id == Tag.id).self_group(), "j")
    with pytest.raises(TenantIsolationError, match="cscope_"):
        await seeded.execute(select(func.count()).select_from(joined))


async def test_alias_over_a_join_is_scoped_inside_its_subquery(seeded):
    links = select(link.c.tag_id).subquery()
    on = exists().where(link.c.tag_id == plain.c.id)
    for joined in [plain.join(links, links.c.tag_id == plain.c.id), plain.join(plain.alias(), on)]:
        stmt = select(func.count()).select_from(alias(joined.self_group(), "j"))
        assert (await _compiled(seeded, stmt)).count("tenant_id = ") == 1


def _tags_with_links():
    return tag.join(link, link.c.tag_id == tag.c.id)


ENTITY_SOURCES = {
    "grouped join": lambda: _tags_with_links().self_group(),
    "select from a grouped join": lambda: (
        select(tag).select_from(_tags_with_links().self_group()).subquery()
    ),
    "select from a join whose columns were replaced": lambda: (
        select(tag, link.c.id.label("link_id"))
        .join(link, link.c.tag_id == tag.c.id)
        .with_only_columns(*tag.c)
        .subquery()
    ),
    "alias of a subquery over a join": lambda: (
        select(tag).select_from(_tags_with_links()).subquery().alias("z")
    ),
    "alias of a window subquery": lambda: (
        select(tag.c.id, func.max(tag.c.name).over().label("name")).subquery().alias("z")
    ),
    "alias of text": lambda: (
        text("select id, name from cscope_tag").columns(tag.c.id, tag.c.name).subquery().alias("z")
    ),
}


@pytest.mark.parametrize("make", ENTITY_SOURCES.values(), ids=ENTITY_SOURCES)
async def test_entity_over_a_wrapped_selectable_is_refused(seeded, make):
    with pytest.raises(TenantIsolationError):
        await seeded.execute(select(func.count()).select_from(aliased(Tag, make())))


async def test_entity_over_an_alias_of_its_own_join_is_refused(seeded):
    joined = alias(tag.join(plain, plain.c.id == tag.c.id).self_group(), "j")
    entity = aliased(Tag, joined)
    stmt = select(entity.name).join(Link, Link.tag_id == entity.id)
    for form in (stmt, stmt.with_only_columns(func.count())):
        with pytest.raises(TenantIsolationError, match="cscope_tag"):
            await seeded.execute(form)


async def test_entity_over_its_own_table_joined_in_a_group_is_scoped(seeded):
    own = aliased(Tag, tag.join(plain, plain.c.id == tag.c.id).self_group())
    assert await _rows(seeded, select(own.name)) == [("used",)]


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


async def test_entity_column_inside_a_function_adds_no_second_predicate(seeded):
    stmt = select(Tag.id).where(func.lower(Tag.name) == func.lower(cast(link.c.id, Text)))
    sql = await _compiled(seeded, stmt)
    assert sql.count("cscope_tag.tenant_id = ") == 1, sql
    assert sql.count("cscope_link.tenant_id = ") == 1, sql
