"""The loader criteria a scope attaches to its models (``query_filter``)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm.util import LoaderCriteriaOption
from sqlalchemy.sql.elements import ColumnElement


class ScopeCriteria(LoaderCriteriaOption):
    """``with_loader_criteria(cls, <expression>, include_aliases=True)``, adapted to aliases.

    SQLAlchemy adapts a callable criteria to an alias, and puts a plain expression
    in the alias's ``ON`` as written. For ``select(Doc).join(other := aliased(Doc), ...)``
    that is a second predicate on ``Doc`` and none on ``other``. A callable would
    fix that, but the cache key of a lambda does not see the values a scope's
    criteria read. So the expression is kept, for its bound values, and its
    columns are adapted here.
    """

    __slots__ = ()
    # Set here, not inherited: SQLAlchemy marks the base class uncacheable.
    _traverse_internals = LoaderCriteriaOption._traverse_internals

    def __init__(self, cls: type, criteria: Any) -> None:
        super().__init__(cls, criteria, include_aliases=True)

    def _resolve_where_criteria(self, ext_info: Any) -> ColumnElement[bool]:
        criteria = super()._resolve_where_criteria(ext_info)
        return ext_info._adapter.traverse(criteria) if ext_info.is_aliased_class else criteria
