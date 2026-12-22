"""A subquery inside a caller's own ``with_loader_criteria()`` option.

SQLAlchemy adds the criteria when it compiles the statement, after the filter
ran. A Core SELECT on a scoped table in there is refused; one built from ORM
entities gets their loader criteria and runs.
"""

from __future__ import annotations

import pytest
from _core_scope_models import Plain, Tag, _rows, make_strict, plain, seeded, soft, tag
from simple_module_db.scoping.tenancy import TenantIsolationError
from sqlalchemy import insert, select, update
from sqlalchemy.orm import with_loader_criteria

__all__ = ["seeded"]


def _by_expression(ids):
    return with_loader_criteria(Plain, Plain.id.in_(ids))


def _by_lambda(ids):
    return with_loader_criteria(Plain, lambda cls: cls.id.in_(ids))


_FORMS = pytest.mark.parametrize("option", [_by_expression, _by_lambda])
_TAG_IDS, _SOFT_IDS = select(tag.c.id), select(soft.c.id)


@_FORMS
@pytest.mark.parametrize("ids", [_TAG_IDS, _SOFT_IDS], ids=["tenant", "soft delete"])
async def test_core_subquery_is_refused(seeded, option, ids):
    with pytest.raises(TenantIsolationError, match="with_loader_criteria"):
        await seeded.execute(select(Plain.id).options(option(ids)))


@_FORMS
async def test_core_subquery_is_refused_in_writes(seeded, option):
    source = select(Plain.id + 100, Plain.name)
    copied = insert(plain).from_select(["id", "name"], source)
    for stmt in [update(Plain).values(name="x"), copied]:
        with pytest.raises(TenantIsolationError, match="with_loader_criteria"):
            await seeded.execute(stmt.options(option(_TAG_IDS)))


@_FORMS
async def test_core_subquery_is_refused_without_a_tenant(seeded, option):
    make_strict(seeded)
    with pytest.raises(TenantIsolationError):
        await seeded.execute(select(Plain.id).options(option(_TAG_IDS)))


@_FORMS
async def test_core_subquery_is_refused_after_the_columns_were_replaced(seeded, option):
    stmt = select(Plain).options(option(_TAG_IDS)).with_only_columns(Plain.id)
    for replaced in (stmt, stmt.with_only_columns(Plain.name)):
        with pytest.raises(TenantIsolationError, match="with_loader_criteria"):
            await seeded.execute(replaced)


@_FORMS
async def test_entity_subquery_is_scoped(seeded, option):
    assert await _rows(seeded, select(Plain.id).options(option(select(Tag.id)))) == [(1,)]


@_FORMS
async def test_unscoped_subquery_runs(seeded, option):
    ids = select(plain.c.id).where(plain.c.id > 1)
    assert await _rows(seeded, select(Plain.id).options(option(ids))) == [(3,)]


@_FORMS
async def test_bypass_runs(seeded, option):
    stmt = select(Plain.id).options(option(_TAG_IDS))
    assert await _rows(seeded, stmt, all_tenants=True) == [(1,), (3,)]
    trashed = select(Plain.id).options(option(select(soft.c.tag_id)))
    assert await _rows(seeded, trashed, include_deleted=True) == [(1,)]
