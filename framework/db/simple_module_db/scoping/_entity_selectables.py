"""``aliased(Model, <subquery, CTE, join or text>)`` entities in a statement (#816).

The ORM renders such an entity from the selectable it was built over, found
through its annotations — not from the statement's FROM list. So
``core_scope`` must not clone one: the clone would be rendered *next to* the
original, under the same name (``subqueryload()`` is built this way).

What the selectable reads is therefore never rewritten. It is either trusted
or refused:

* a relationship loader's statement (``subqueryload``) wraps the parent
  statement, which was scoped when it ran — trusted;
* a selectable that reads only the entity's own table, in its own ``FROM``,
  is covered by the entity's loader criteria (``include_aliases``) on the
  rows it returns — allowed; so is a ``Join`` of the entity's own table with
  tables that are not scoped;
* any other selectable that reads a tenant-scoped or soft-deletable table
  through Core (``select(Model.__table__)``, a nested ``select(t.c.x)``, a
  join) is refused with ``TenantIsolationError``. Built from ORM entities
  (``select(Model)``) it is scoped by the loader criteria and runs;
* SQL text (``text().columns()``, bare or as a subquery / CTE) under an
  entity of a scoped table is refused: no filter can read what it selects.

A ``with_loader_criteria()`` option of the caller is held to the same rule
(``refuse_core_criteria``): SQLAlchemy adds it after the filter ran.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import chain
from typing import Any

from sqlalchemy.orm.util import LoaderCriteriaOption
from sqlalchemy.sql.elements import FunctionFilter, Over, WithinGroup
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import (
    CompoundSelect,
    FromClause,
    FromGrouping,
    Join,
    Select,
)

from simple_module_db.scoping._core_clone import reachable
from simple_module_db.scoping._core_joins import (
    _base_name,
    _is_orm,
    _unwrapped,
    is_plain_leaf,
    is_scoped_leaf,
)
from simple_module_db.scoping._core_walk import (
    aliased_selectable,
    froms_read,
    is_textual,
    reads_text_as_scoped,
    references_plain,
)
from simple_module_db.scoping.tenancy import TenantIsolationError

AliasedGuard = Callable[[Any, Any, set[str]], None]

# Functions that read one row at a time; any other (an aggregate such as ``max``,
# ``any_value`` or a custom ``GenericFunction``) may combine every tenant's rows
# even without a GROUP BY, so it makes the own-rows shortcut decline. Names, since
# ``func.<name>`` builds a plain ``Function`` for any name SQLAlchemy has no class for.
_ROW_WISE = frozenset(
    {
        "abs", "ceil", "ceiling", "char_length", "coalesce", "concat", "current_date",
        "current_time", "current_timestamp", "floor", "ifnull", "instr", "length",
        "localtime", "localtimestamp", "lower", "ltrim", "now", "nullif", "replace",
        "round", "rtrim", "substr", "substring", "trim", "upper",
    }
)  # fmt: skip


class StatementParts:
    """One pass over a statement: its ORM options and its aliased-entity selectables."""

    def __init__(self, stmt: Any) -> None:
        self.options: list[Any] = []
        self.entities: dict[int, tuple[Any, Any]] = {}  # id(selectable) -> (insp, selectable)
        annotated: list[Any] = []
        for el in reachable(stmt):
            self.options.extend(getattr(el, "_with_options", ()))
            if _is_orm(el):
                selectable = aliased_selectable(el)
                if selectable is not None:
                    self.entities.setdefault(
                        id(selectable), (el._annotations["parententity"], selectable)
                    )
                if isinstance(el, FromClause):
                    annotated.append(el)
        # The annotated copies of an entity's selectable (``select_from(P)``)
        # are as much the entity's as the selectable itself.
        self.keep = [sel for _insp, sel in self.entities.values()]
        if self.entities:
            self.keep += [el for el in annotated if id(el._deannotate()) in self.entities]
        self.opaque = frozenset(self.entities)


def check_entities(parts: StatementParts, names: set[str], guard: AliasedGuard | None) -> None:
    if guard is None:
        return
    for insp, selectable in parts.entities.values():
        if references_plain(selectable, names) or reads_text_as_scoped(insp, selectable, names):
            guard(insp, selectable, names)


def refuse_aliased_core(insp: Any, selectable: Any, names: set[str]) -> None:
    """The guard for statements a caller wrote (not relationship loads)."""
    entity = insp.mapper.class_.__name__
    if is_textual(selectable):
        raise TenantIsolationError(
            f"aliased({entity}) over SQL text is not tenant-scoped: the filter cannot read "
            "what the text selects; build the selectable from ORM entities (select(Model)) "
            "or run it under all_tenants() (with include_deleted=True for trashed rows)"
        )
    if _own_rows_only(insp, selectable, names):
        return
    leaves = (el for el in reachable(selectable) if is_scoped_leaf(el, names))
    tables = sorted({str(_base_name(el)) for el in leaves})
    raise TenantIsolationError(
        f"aliased({entity}) over a selectable that reads "
        f"{', '.join(repr(t) for t in tables) or 'a scoped table'} through Core is not "
        "tenant-scoped; build the selectable from ORM entities (select(Model)) or run "
        "it under all_tenants() (with include_deleted=True for trashed rows)"
    )


def refuse_core_criteria(statement: Any, names: set[str]) -> None:
    """Refuse a ``with_loader_criteria()`` option that reads a scoped table through Core.

    SQLAlchemy adds the criteria when it compiles the statement, so a SELECT in
    them is never rewritten. One built from ORM entities is scoped by theirs.
    """
    # ``with_only_columns()`` moves the options set before it. Those of a nested SELECT
    # do nothing: SQLAlchemy reads only the outermost statement's.
    groups = (statement, *getattr(statement, "_memoized_select_entities", ()))
    for option in chain.from_iterable(getattr(g, "_with_options", ()) for g in groups):
        if not isinstance(option, LoaderCriteriaOption):
            continue
        mappers = option._all_mappers() if option.deferred_where_criteria else [None]
        for mapper in mappers:
            criteria = (
                option.where_criteria
                if mapper is None
                else option.where_criteria._resolve_with_args(mapper.entity)
            )
            if references_plain(criteria, names):
                raise TenantIsolationError(
                    "with_loader_criteria() reads a scoped table through Core, which is not "
                    "tenant-scoped; build its subquery from ORM entities (select(Model.id)) or "
                    "run the statement under all_tenants() (with include_deleted=True for "
                    "trashed rows)"
                )


def _own_rows_only(insp: Any, selectable: Any, names: set[str]) -> bool:
    """``aliased(Doc, select(doc).where(doc.c.x == ...).subquery())``: one SELECT, own table.

    No join, no grouping, window function or function outside a small set of
    row-wise ones, no scoped table other than the entity's own (those of its
    mapper, so a joined-inheritance entity's base table counts), and no nested
    SELECT reading one — so every row it returns is a row of the entity's
    tables, and the entity's loader criteria, applied to the alias, filter
    exactly those rows.
    """
    inner = _unwrapped(selectable)
    if isinstance(inner, (Join, FromGrouping)):
        return _own_join_only(insp, inner, names)
    if not isinstance(inner, Select):
        return False
    # ``with_only_columns()`` moves the join steps taken before it.
    if any(group._setup_joins for group in (inner, *inner._memoized_select_entities)):
        return False
    froms = froms_read(inner)
    if any(isinstance(_unwrapped(f), (Join, FromGrouping)) for f in (*inner._from_obj, *froms)):
        return False
    # Grouping, aggregates and window functions combine rows *before* the entity's
    # criteria filter the result, so a row of this tenant could carry other tenants' data.
    if inner._group_by_clauses or inner._having_criteria or _combines_rows(inner):
        return False
    own = _own_tables(insp)
    if any(is_scoped_leaf(f, names) and f not in own for f in froms):
        return False
    return not any(
        el is not inner and isinstance(el, (Select, CompoundSelect)) and references_plain(el, names)
        for el in reachable(inner)
    )


def _own_join_only(insp: Any, join: Join | FromGrouping, names: set[str]) -> bool:
    """``aliased(Doc, doc.join(tag))``: the entity's own table(s) joined to unscoped tables.

    Every row carries one row of the entity's tables, which its loader
    criteria filter. The entity's tables are those of its mapper (and of a
    ``with_polymorphic`` entity's mappers), so the flat alias the ORM builds
    for joined inheritance counts too. Each may appear once: a second copy of
    one, any other scoped table, a subquery or text on a side, or an ``ON``
    clause with a nested SELECT reading a scoped table through Core is not
    covered.
    """
    own = _own_tables(insp)
    met: set[Any] = set()
    stack: list[Any] = [join]
    while stack:
        node = stack.pop()
        if isinstance(node, FromGrouping):
            stack.append(node.element)
        elif isinstance(node, Join):
            stack.extend((node.left, node.right))
            nested = (
                el for el in reachable(node.onclause) if isinstance(el, (Select, CompoundSelect))
            )
            if any(references_plain(el, names) for el in nested):
                return False
        elif not is_plain_leaf(node):
            return False
        elif is_scoped_leaf(node, names):
            base = _unwrapped(node)
            if base not in own or base in met:
                return False
            met.add(base)
    return True


def _own_tables(insp: Any) -> set[Any]:
    """The tables of the entity's mapper and of a ``with_polymorphic`` entity's mappers."""
    return {t for m in (insp.mapper, *insp.with_polymorphic_mappers) for t in m.tables}


def _combines_rows(inner: Select) -> bool:
    """A function in ``inner`` itself that is not row-wise (a nested SELECT is its own)."""
    stack = list(inner.get_children())
    while stack:
        el = stack.pop()
        if isinstance(el, (Select, CompoundSelect)):
            continue
        if isinstance(el, (Over, WithinGroup, FunctionFilter)):
            return True
        if (
            isinstance(el, FunctionElement)
            and str(getattr(el, "name", "")).lower() not in _ROW_WISE
        ):
            return True
        stack.extend(el.get_children())
    return False


__all__ = [
    "AliasedGuard",
    "StatementParts",
    "check_entities",
    "refuse_aliased_core",
    "refuse_core_criteria",
]
