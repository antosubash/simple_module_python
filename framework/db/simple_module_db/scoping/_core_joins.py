"""Tenant / soft-delete criteria for Core joins over ``Model.__table__`` (#506).

ORM joins get their criteria from ``with_loader_criteria``, which renders into
each join's ``ON``, but only for the entities a statement selects or steps to.
A Core join — ``tag.outerjoin(link, ...)`` in ``select_from``, or
``select(...).outerjoin(link, ...)`` on a raw table — has no loader criteria,
and a ``WHERE`` on its nullable side would turn the outer join into an inner
one. So this module rewrites the joins themselves:

* a LEFT join's nullable (right) side gets its predicates in ``ON``, which
  filters it exactly;
* a FULL join preserves both sides, and ``ON`` never removes a preserved row,
  so both sides' predicates go in ``ON`` *and* each side owes
  ``pred OR <side padded>`` (its primary key ``IS NULL``) to whatever encloses
  the join — that drops another tenant's (or a trashed) row coming back
  unmatched while keeping the NULL padding the join adds;
* an INNER join's sides, and a LEFT join's preserved side, owe their
  predicates to the enclosing join's ``ON`` — or, at the top, to ``WHERE``.

The FULL-join form is exact, not merely safe: a row survives only if every
side that is present passed its own predicates, which is what pre-filtering
both inputs would give, without wrapping the tables in subqueries (which
would break every column reference to them).

A parenthesised join (``join.self_group()``) is scoped like a bare one, and a
``TABLESAMPLE`` of a table like the table. An alias over a join of scoped
tables has no place for their predicates and is refused (``refuse_unreadable``).

An entity that only an ``orm.join()`` names (``select_from(orm.join(A, B))``)
has no loader criteria either, so its sides are scoped like Core tables; an
entity the columns also name keeps its loader criteria in ``WHERE`` as well.

Every leaf scoped inside a join is reported back, so the caller does not also
``WHERE``-filter it through the columns clause. ``_core_steps`` applies this to
the ``FROM`` list and the ``.join()`` steps of each SELECT in a statement,
nested ones included.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from sqlalchemy import and_, or_
from sqlalchemy.orm.util import _ORMJoin
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import (
    AliasedReturnsRows,
    FromClause,
    FromGrouping,
    Join,
    SelectBase,
    TableClause,
    Values,
)

from simple_module_db.scoping.tenancy import TenantIsolationError

Predicates = Callable[[Any], list[Any]]


def _unwrapped(from_obj: Any) -> Any:
    """What an alias, subquery, CTE, ``TABLESAMPLE`` or ``LATERAL`` (they nest) is built over."""
    while isinstance(from_obj, AliasedReturnsRows):
        from_obj = from_obj.element
    return from_obj


def _base_name(from_obj: Any) -> str | None:
    if _is_entity_subquery(from_obj):  # its rows are rows of the entity's table
        return from_obj._annotations["parententity"].mapper.local_table.name
    return getattr(_unwrapped(from_obj), "name", None)


def _is_orm(el: Any) -> bool:
    """An ORM entity or column. ``orm.join(A, B)`` is a join of entities, not one itself."""
    return "parententity" in getattr(el, "_annotations", {}) and not isinstance(el, _ORMJoin)


def _is_entity_subquery(node: Any) -> bool:
    """``aliased(Model, <subquery or CTE>)`` as a FROM."""
    return _is_orm(node) and isinstance(_unwrapped(node), SelectBase)


def is_plain_leaf(node: Any) -> bool:
    """A Core table, or an alias / sample of one — not an ORM-annotated occurrence."""
    return not _is_orm(node) and isinstance(_unwrapped(node), TableClause)


def is_scoped_leaf(node: Any, names: set[str]) -> bool:
    """A plain Core table (or alias of one) whose base table is one of ``names``."""
    return is_plain_leaf(node) and _base_name(node) in names


def _padded(leaf: Any) -> Any | None:
    """``leaf``'s row is the NULL padding of an outer join: its primary key is NULL."""
    pk = list(leaf.primary_key)
    return and_(*(c.is_(None) for c in pk)) if pk else None


def table_leaves(from_obj: Any) -> Iterator[Any]:
    """The tables ``from_obj`` itself reads, through wrappers and joins, ORM ones included.

    An entity over a subquery counts as a table: its rows are the entity's.

    A subquery, CTE, ``VALUES`` or table function ends the walk: any SELECT or
    DML inside it (or inside an ``ON``) is scoped where the traversal visits it.
    """
    stack = [from_obj]
    while stack:
        node = stack.pop()
        base = _unwrapped(node)
        if isinstance(base, TableClause) or _is_entity_subquery(node):
            yield node
        elif isinstance(base, FromClause) and not isinstance(base, (Values, FunctionElement)):
            stack.extend(c for c in base.get_children() if isinstance(c, FromClause))


def refuse_unreadable(node: Any, predicates_for: Predicates) -> None:
    """Raise if ``node`` is a wrapper over a join that reads a scoped table.

    ``alias(a.join(b).self_group())`` has no place for ``a``'s predicates.
    Passing it over would return every tenant's rows, so it fails closed.
    """
    if _is_orm(node) or not isinstance(node, AliasedReturnsRows) or is_plain_leaf(node):
        return
    for leaf in table_leaves(node):
        if predicates_for(leaf):
            raise TenantIsolationError(
                f"{type(node).__name__} over a join reads {_base_name(leaf)!r} in a form the "
                "tenant filter cannot scope; select from the tables or a subquery instead, or "
                "run it under all_tenants() (with include_deleted=True for trashed rows)"
            )


def target_entity(target: Any) -> Any:
    """The mapper or aliased entity a step joins in, named or through a relationship."""
    prop = getattr(target, "property", None)
    if prop is not None:
        return getattr(target, "_of_type", None) or prop.entity
    return getattr(target, "_annotations", {}).get("parententity")


class Scoper:
    def __init__(self, predicates_for: Predicates) -> None:
        self.predicates_for = predicates_for
        self.covered: list[Any] = []
        # keyed by id; the Join is kept so its id is not reused while scoping
        self._joins: dict[int, tuple[Join, Any]] = {}

    def scope(self, node: Any) -> tuple[Any, list[Any]]:
        """``node`` with its joins scoped, and the predicates its rows still owe."""
        if isinstance(node, Join) and not _is_orm(node):
            return self._join(node)
        if isinstance(node, FromGrouping):  # a join nested as another join's side
            inner, owed = self._side(node.element)
            return (node if inner is node.element else FromGrouping(inner)), owed
        if not is_plain_leaf(node):
            refuse_unreadable(node, self.predicates_for)
            return node, []
        preds = self.predicates_for(node)
        if preds:
            self.covered.append(node)
        return node, [(node, preds)] if preds else []

    def _join(self, node: Join) -> tuple[Any, list[Any]]:
        """Each ``Join`` is scoped once: named again, it is the same FROM and owes nothing more."""
        if id(node) in self._joins:
            return self._joins[id(node)][1], []
        scoped, owed = self._scoped_join(node)
        self._joins[id(node)] = (node, scoped)
        return scoped, owed

    def _side(self, node: Any) -> tuple[Any, list[Any]]:
        """A side of a join. Loader criteria skip an entity that only the join names."""
        if not _is_orm(node):
            return self.scope(node)
        return node, self.tables(node)

    def tables(self, node: Any) -> list[tuple]:
        """What the tables ``node`` reads owe, those of an ORM entity included."""
        try:
            owed = [(leaf, self.predicates_for(leaf)) for leaf in table_leaves(node)]
        except AttributeError as exc:  # a subquery that does not select the scope's column
            if not any(_is_entity_subquery(leaf) for leaf in table_leaves(node)):
                raise
            raise TenantIsolationError(
                f"a joined entity over a subquery has no column to scope it by ({exc}); select "
                "the whole model in the subquery, or run it under all_tenants() (with "
                "include_deleted=True for trashed rows)"
            ) from exc
        owed = [(leaf, preds) for leaf, preds in owed if preds]
        self.covered.extend(leaf for leaf, _preds in owed)
        return owed

    def _scoped_join(self, node: Join) -> tuple[Any, list[Any]]:
        left, owed_left = self._side(node.left)
        right, owed_right = self._side(node.right)
        if node.full:  # ``join(full=True)`` leaves ``isouter`` False
            on, owed = owed_left + owed_right, [or_padded(o) for o in owed_left + owed_right]
        elif not node.isouter:
            on, owed = [], owed_left + owed_right
        else:
            on, owed = owed_right, owed_left
        if not on and left is node.left and right is node.right:
            return node, owed
        onclause = and_(node.onclause, *flatten(on)) if on else node.onclause  # ty: ignore[invalid-argument-type]
        return Join(left, right, onclause, isouter=node.isouter, full=node.full), owed


def or_padded(owed: tuple) -> tuple:
    """``owed`` as ``pred OR <leaf padded>``: tagged with a third item so it is padded once."""
    if len(owed) == 3:
        return owed
    leaf, preds = owed
    padded = _padded(leaf)
    # No primary key to tell padding apart: keep the plain predicates, which
    # over-filter (drop the padded rows) but never leak.
    return (leaf, preds) if padded is None else (leaf, [or_(and_(*preds), padded)], True)


def flatten(owed: list[tuple]) -> list[Any]:
    return [p for _leaf, preds, *_ in owed for p in preds]


def same_from(a: Any, b: Any) -> bool:
    """One FROM occurrence: the same object, or clones of one (an alias the traversal
    copied while a column still points at the original — SQL renders them as one)."""
    return a is b or not a._cloned_set.isdisjoint(b._cloned_set)
