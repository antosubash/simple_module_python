"""Reach every subquery and CTE a statement reads, also those only its columns name.

``visitors.cloned_traverse`` takes a column for a leaf. A subquery that only
columns name — joined into an UPDATE / DELETE, or left behind by
``with_only_columns()`` — is then never visited, and a column visited before
its subquery keeps pointing at the original. Here a column of a subquery or CTE
leads to it, and becomes the same column of its clone.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any

from sqlalchemy.sql import visitors
from sqlalchemy.sql.dml import UpdateBase
from sqlalchemy.sql.elements import ColumnClause
from sqlalchemy.sql.selectable import SelectBase

from simple_module_db.scoping._core_joins import _is_orm, _unwrapped, is_plain_leaf


def clone_statement(
    stmt: Any, stop_on: Iterable[Any], visit: Mapping[str, Callable[[Any], None]]
) -> Any:
    """``cloned_traverse(stmt, {"stop_on": ...}, visit)`` that follows subquery columns.

    ``visit`` gets each clone after its children, and may change it in place.
    One clone is made per object, so all its users keep sharing it.
    """
    shared = set(stop_on)
    cloned: dict[int, Any] = {}

    def clone(el: Any, **kw: Any) -> Any:
        if el in shared:
            return el
        if id(el) in cloned:
            return cloned[id(el)]
        if _is_whole_table(el):
            return el
        new = kw["replace"](el) if "replace" in kw else None
        if new is None and _names_subquery(el):
            kw.pop("replace", None)  # it is about the SELECT being copied, not the subquery
            new = _same_column(el, clone(el.table, **kw))
        if new is not None:
            cloned[id(el)] = new
            return new
        cloned[id(el)] = new = el._clone(clone=clone, **kw)
        new._copy_internals(clone=clone, **kw)
        visitor = visit.get(new.__visit_name__)
        if visitor is not None:
            visitor(new)
        return new

    def deferred_copy_internals(el: Any) -> Any:
        return clone_statement(el, shared, visit)

    return clone(stmt, deferred_copy_internals=deferred_copy_internals)


def reachable(stmt: Any) -> Iterator[Any]:
    """Every element ``clone_statement`` reaches: ``visitors.iterate`` plus subquery columns."""
    stack = [stmt]
    seen: dict[int, Any] = {}  # keeps each object, so that no id is reused
    while stack:
        el = stack.pop()
        if id(el) in seen:
            continue
        seen[id(el)] = el
        yield el
        stack.extend(el.get_children())
        if _names_subquery(el):
            stack.append(el.table)


def names_entity(stmt: Any) -> bool:
    """Whether ``stmt`` names an ORM entity at any depth, also in a subquery only columns name."""
    return any(_is_orm(el) for el in reachable(stmt))


def _is_whole_table(el: Any) -> bool:
    """A table, alias or sample. Its columns are shared by a copy but name the original,
    and SQLAlchemy cannot tell which of two copies a join starts from."""
    return is_plain_leaf(el) and not any(isinstance(x, SelectBase) for x in visitors.iterate(el))


def _names_subquery(el: Any) -> bool:
    return (
        isinstance(el, ColumnClause)
        and not _is_orm(el)
        and isinstance(_unwrapped(el.table), (SelectBase, UpdateBase))  # or a DML CTE
    )


def _same_column(column: Any, table: Any) -> Any:
    if table is column.table:
        return column
    plain = column._deannotate()  # a column that carries annotations is not the one listed
    pairs = zip(column.table.c, table.c, strict=True)
    found = next(new for old, new in pairs if old is plain)
    return found if plain is column else found._annotate(column._annotations)
