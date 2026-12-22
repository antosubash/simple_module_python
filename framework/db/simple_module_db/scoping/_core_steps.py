"""Scope a SELECT's ``FROM`` joins and its ``.join()`` steps over Core tables (#506).

SQLAlchemy keeps ``.join()``, ``.join_from()`` and their outer forms as *steps*
and builds the joins when it compiles. A step names a target, an ``ON`` and
sometimes its left side (``join_from(left, target)``); without one, the left
side is found among the FROMs so far. ``with_only_columns()`` moves the steps
taken before it, and the columns their left side may come from, into
``_memoized_select_entities``: the new columns no longer mention those tables,
but the ``FROM`` still reads them. All of these are scoped here, with the join
rules of ``_core_joins``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from sqlalchemy import and_, exc
from sqlalchemy.sql.selectable import FromClause, FromGrouping, Join, Select

from simple_module_db.scoping._core_joins import (
    Predicates,
    Scoper,
    _is_orm,
    flatten,
    is_plain_leaf,
    or_padded,
    refuse_unreadable,
    same_from,
    table_leaves,
)
from simple_module_db.scoping._core_walk import plain_froms


class JoinScope:
    """What scoping one SELECT's joins produced, for the caller to install."""

    def __init__(
        self, from_obj: tuple, setup_joins: tuple, memoized: tuple, where: list, covered: list
    ) -> None:
        self.from_obj = from_obj
        self.setup_joins = setup_joins
        self.memoized = memoized
        self.where = where
        self.covered = covered

    def install(self, stmt: Any) -> None:
        if self.covered:
            stmt._from_obj, stmt._setup_joins = self.from_obj, self.setup_joins
            stmt._memoized_select_entities = self.memoized


def _with_steps(memoized: Any, steps: tuple) -> Any:
    out = memoized._clone()
    out._setup_joins = steps
    return out


def scope_replaced_subqueries(stmt: Any, rescope: Callable[[Any], Any]) -> None:
    """Scope the subqueries and CTEs that only columns ``with_only_columns()`` replaced name.

    The traversal reaches a subquery through the columns a SELECT has now. A
    replaced column serves only to find the left side of a join, so the scoped
    FROM itself can stand in for it.
    """
    groups = []
    for group in stmt._memoized_select_entities:
        raw: list[Any] = []
        for el in group._raw_columns:
            old = [] if _is_orm(el) else plain_froms([el])
            new = [_scoped_from(stmt, f, rescope) for f in old]
            changed = any(n is not o for n, o in zip(new, old, strict=True))
            raw.extend(new if changed else [el])
        out = group._clone()
        out._raw_columns = raw
        groups.append(out)
    stmt._memoized_select_entities = tuple(groups)


def _scoped_from(stmt: Select, from_obj: Any, rescope: Callable[[Any], Any]) -> Any:
    """``from_obj`` scoped, as the one object the rest of ``stmt`` names it by.

    SQLAlchemy cannot find the left side of a join among two copies of a FROM.
    A cloned alias shares its columns with the original, so the original is what
    an ``ON`` and a predicate name; a subquery named in ``stmt`` was scoped there.
    """
    if is_plain_leaf(from_obj):
        column = next(iter(from_obj.c), None)  # ``table("t")`` has no columns to name it by
        return from_obj if column is None else column.table
    named = (f for f in stmt._iterate_from_elements() if same_from(f, from_obj))
    copy = next(named, None)
    return rescope(from_obj) if copy is None else copy


def scope_joins(stmt: Select, predicates_for: Predicates) -> JoinScope:
    """Scope ``stmt``'s Core joins: its ``FROM`` joins and ``.join()`` steps.

    ``covered`` lists every plain leaf filtered here — in ``ON`` or through
    ``where`` — which must not get another ``WHERE`` predicate from the
    caller: on a nullable side it would make the outer join inner.
    ``predicates_for`` raises under strict mode with no tenant bound, so a
    Core join fails closed like everything else.

    Once any ``.join()`` step is FULL, every ``WHERE`` predicate owed here
    takes the padded form ``pred OR <pk> IS NULL``. That is never a leak —
    a primary key is NULL only on a row an outer join padded, which carries
    nothing of that table — and it is what keeps the FULL join's left side
    from being filtered down to a RIGHT join.
    """
    scoper = Scoper(predicates_for)
    owed: list[tuple] = []
    froms: list[Any] = []
    groups = [*stmt._memoized_select_entities, stmt]
    entries = [entry for group in groups for entry in group._setup_joins]
    # Cloning a SELECT adds a Join its columns or targets hold to ``_from_obj``.
    # As a step's target it is scoped, and rendered, there.
    targets = {id(j) for entry in entries for j in _joins_in(entry[0])}
    for from_obj in stmt._from_obj:
        if id(from_obj) in targets:
            continue
        if isinstance(from_obj, (Join, FromGrouping)):
            from_obj, more = scoper.scope(from_obj)
            owed.extend(more)
        froms.append(from_obj)
    steps = [
        tuple(_scope_step(stmt, group, i, scoper, owed) for i in range(len(group._setup_joins)))
        for group in groups
    ]
    _scope_replaced_columns(stmt, entries, scoper, owed)
    if any(entry[3].get("full") for entry in entries):
        owed = [or_padded(o) for o in owed]
    *memoized, setup_joins = steps
    kept = tuple(map(_with_steps, stmt._memoized_select_entities, memoized))
    return JoinScope(tuple(froms), setup_joins, kept, flatten(owed), scoper.covered)


def _joins_in(node: Any) -> Iterator[Join]:
    if isinstance(node, FromGrouping):
        yield from _joins_in(node.element)
    elif isinstance(node, Join):
        yield node
        yield from _joins_in(node.left)
        yield from _joins_in(node.right)


def _scope_step(stmt: Select, group: Any, index: int, scoper: Scoper, owed: list[tuple]) -> tuple:
    """One ``select(...).join(target, onclause)`` step over a Core target.

    The target is scoped like a ``Join``'s right side, and an explicit left
    side (``join_from``) like a FROM of its own: it owes ``WHERE``. A FULL step
    also preserves its left side — the FROM built so far — so that side's plain
    leaves get their (padded) predicates in this ``ON`` and owe the padded
    form to ``WHERE``. Without an explicit ``onclause`` the one SQLAlchemy
    infers is used; if it cannot be resolved, predicates fall back to plain
    ``WHERE`` (over-filters, never leaks).
    """
    target, onclause, from_, flags = group._setup_joins[index]
    full = bool(flags.get("full"))
    outer = full or bool(flags.get("isouter"))
    from_ = _scope_left(from_, scoper, owed)
    target, target_owed = scoper.scope(target)
    resolved = None
    if full or (outer and onclause is None and target_owed):
        resolved = _resolved_join(stmt, group, index)
    left_owed = _left_owed(resolved.left, scoper, owed) if full and resolved is not None else []
    if not target_owed and not left_owed:
        return (target, onclause, from_, flags)
    if onclause is None and resolved is not None:
        onclause = resolved.onclause
    if not outer or onclause is None:
        owed.extend(target_owed)
        return (target, onclause, from_, flags)
    on = [*target_owed, *(or_padded(o) for o in left_owed)]
    if full:
        owed.extend(target_owed)
    return (target, and_(onclause, *flatten(on)), from_, flags)  # ty: ignore[invalid-argument-type]


def _scope_left(from_: Any, scoper: Scoper, owed: list[tuple]) -> Any:
    """The explicit left side of a step. An ORM entity is left to its loader criteria."""
    if isinstance(from_, (Join, FromGrouping)):
        from_, more = scoper.scope(from_)
        owed.extend(more)
    elif from_ is not None:
        refuse_unreadable(from_, scoper.predicates_for)
        _left_owed(from_, scoper, owed)
    return from_


def _scope_replaced_columns(
    stmt: Select, entries: list[tuple], scoper: Scoper, owed: list[tuple]
) -> None:
    """The left side of a step whose columns ``with_only_columns()`` has replaced.

    ``select(doc.c.id).join(tag, ...).with_only_columns(func.count())`` reads
    ``doc``, but only its replaced column says so. So does a replaced entity
    (``select(Doc).join(...)``), which gets no loader criteria any more; one a
    step joins in keeps them in its ``ON``. A replaced column whose table is
    not in the final FROM is skipped: a predicate would add the table.
    """
    joined = [_target_entity(entry[0]) for entry in entries]
    found: list[Any] = []
    for group in stmt._memoized_select_entities:
        if not group._setup_joins:
            continue
        for el in group._raw_columns:
            if not _is_orm(el):
                found.extend(plain_froms([el]))
            elif isinstance(el, FromClause) and el._annotations["parententity"] not in joined:
                found.extend(table_leaves(el))
    if not found:
        return
    # The final FROM holds the tables themselves, without the entity's annotations. An
    # error here is the one compiling would raise: it must not leave the table unscoped.
    read = [x._deannotate() for f in stmt.get_final_froms() for x in table_leaves(f)]
    for from_obj in found:
        refuse_unreadable(from_obj, scoper.predicates_for)
        leaf = next((r for r in read if same_from(from_obj, r)), None)
        if leaf is not None:  # a Core FROM as the step names it: another copy is ambiguous
            _left_owed(from_obj if is_plain_leaf(from_obj) else leaf, scoper, owed)


def _target_entity(target: Any) -> Any:
    """The mapper or aliased entity a step joins in, named or through a relationship."""
    prop = getattr(target, "property", None)
    if prop is not None:
        return getattr(target, "_of_type", None) or prop.entity
    return getattr(target, "_annotations", {}).get("parententity")


def _resolved_join(stmt: Select, group: Any, index: int) -> Join | None:
    """The ``Join`` SQLAlchemy builds for one step: its left side and ``ON``."""
    target, steps = group._setup_joins[index][0], group._setup_joins[: index + 1]
    probe = stmt._generate()
    if group is stmt:
        probe._setup_joins = steps
    else:
        memoized = stmt._memoized_select_entities
        earlier = memoized[: memoized.index(group)]
        probe._memoized_select_entities = (*earlier, _with_steps(group, steps))
        probe._setup_joins = ()
    try:
        froms = probe.get_final_froms()
    except exc.SQLAlchemyError:
        return None
    for from_obj in froms:
        for node in _joins_in(from_obj):
            if node.right is target or getattr(node.right, "element", None) is target:
                return node
    return None


def _left_owed(left: Any, scoper: Scoper, owed: list[tuple]) -> list[tuple]:
    """What the plain leaves preserved on a FULL step's left side owe.

    A leaf already filtered in an earlier outer join's ``ON`` owes nothing;
    one already owing ``WHERE`` predicates is reported as is; one nobody has
    scoped yet (a columns-clause FROM) is scoped here and joins ``owed``.
    """
    found: list[tuple] = []
    stack = [left]
    while stack:
        node = stack.pop()
        if isinstance(node, FromGrouping):
            stack.append(node.element)
        elif isinstance(node, Join):
            stack.extend((node.left, node.right))
        elif is_plain_leaf(node):
            mine = [o for o in owed if same_from(o[0], node)]
            if mine:
                found.extend(mine)
            elif not any(same_from(node, c) for c in scoper.covered):
                preds = scoper.predicates_for(node)
                if preds:
                    scoper.covered.append(node)
                    owed.append((node, preds))
                    found.append((node, preds))
    return found
