"""Batched UI ability resolution for ``ResourcePolicy``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from simple_module_core.access.resources import (
    ACTION_DELETE,
    ACTION_EDIT,
    ACTION_SHARE,
    ACTION_VIEW,
    ResourcePolicy,
    ResourcePrincipal,
)
from simple_module_core.access.user_directory import chunked
from sqlalchemy import inspect, select
from sqlalchemy.exc import NoInspectionAvailable

from simple_module_db.scoping._builtin_scopes import soft_delete_scope, tenant_scope
from simple_module_db.scoping.scopes import ResolvedScope, resolve_scopes

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_DEFAULT_ACTIONS: tuple[str, ...] = (ACTION_VIEW, ACTION_EDIT, ACTION_DELETE, ACTION_SHARE)


def _normalize_actions(actions: Sequence[str]) -> list[str]:
    if isinstance(actions, str):
        raise ValueError("actions must be a sequence of action names, not a string")
    normalized: list[str] = []
    seen: set[str] = set()
    for action in actions:
        if not isinstance(action, str) or not action or action != action.strip():
            raise ValueError(f"action name must be a non-empty string, got {action!r}")
        if action not in seen:
            seen.add(action)
            normalized.append(action)
    return normalized


def _single_pk(model: type[Any]) -> tuple[str, Any, frozenset[str]]:
    mapper = inspect(model)
    if len(mapper.primary_key) != 1:
        raise ValueError(f"{model.__name__} must have a single-column primary key")
    pk_col = mapper.primary_key[0]
    pk_attr = mapper.get_property_by_column(pk_col).key
    column_keys = frozenset(attr.key for attr in mapper.column_attrs)
    return pk_attr, getattr(model, pk_attr), column_keys


def _resolve_model_scopes(
    session: AsyncSession, model: type[Any]
) -> tuple[list[ResolvedScope], bool]:
    """Return active scopes for *model* and whether any custom scope requires SQL."""
    active: list[ResolvedScope] = []
    has_custom = False
    for rs in resolve_scopes(session.sync_session, {}):
        if model not in rs.scope._classes:
            continue
        if rs.required:
            raise rs.scope.missing_error(model.__name__, "read")
        if not rs.active:
            continue
        active.append(rs)
        if rs.scope not in (soft_delete_scope, tenant_scope):
            has_custom = True
    return active, has_custom


def _has_unloaded_columns(row: Any, column_keys: frozenset[str]) -> bool:
    try:
        state = inspect(row)
    except NoInspectionAvailable:
        return False
    return bool(state.unloaded & column_keys)


def _inspect_row(row: Any, pk_attr: str, column_keys: frozenset[str]) -> tuple[Any, bool]:
    """Return ``(row_id, has_unloaded_columns)`` without triggering lazy refreshes."""
    try:
        state = inspect(row)
    except NoInspectionAvailable:
        return getattr(row, pk_attr), False
    unloaded = bool(state.unloaded & column_keys)
    if pk_attr in state.unloaded and state.identity:
        return state.identity[0], unloaded
    return getattr(row, pk_attr), unloaded


def _row_passes_builtin_scopes(row: Any, active_scopes: Sequence[ResolvedScope]) -> bool:
    for rs in active_scopes:
        if rs.scope is soft_delete_scope and getattr(row, "is_deleted", None) is not False:
            return False
        if rs.scope is tenant_scope and getattr(row, "tenant_id", None) != rs.value:
            return False
    return True


async def _filter_ids(
    session: AsyncSession,
    policy: ResourcePolicy,
    principal: ResourcePrincipal,
    action: str,
    pk_col: Any,
    ids: Sequence[Any],
) -> set[Any]:
    allowed: set[Any] = set()
    for batch in chunked(ids):
        stmt = policy.filter(principal, action, select(pk_col).where(pk_col.in_(batch)))
        allowed.update((await session.execute(stmt)).scalars().all())
    return allowed


async def resolve_can_map(
    session: AsyncSession,
    policy: ResourcePolicy,
    principal: ResourcePrincipal,
    model: type[Any],
    rows: Sequence[Any],
    actions: Sequence[str] = _DEFAULT_ACTIONS,
) -> dict[Any, dict[str, bool]]:
    """Batch-resolve UI ability flags for *rows* as ``{row_pk: {action: bool}}``.

    Pass *rows* loaded under the active scopes. Active built-in scopes
    (``SoftDeleteMixin``, ``MultiTenantMixin``) are enforced before the
    ``policy.can`` fast path, while active custom scopes and rows with deferred
    columns fall back to batched scoped SQL. ``ACTION_VIEW`` is checked first so
    any row *principal* cannot view is omitted (404-vs-403 invariant). Fallback
    ``policy.filter`` queries are chunked (at most one query per action per
    chunk). Output is strictly ``dict[str, bool]`` over *actions* — UI hints
    only; server-side ``RequiresResource`` remains mandatory.
    """
    action_list = _normalize_actions(actions)
    pk_attr, pk_col, column_keys = _single_pk(model)
    if not rows:
        return {}

    active_scopes, has_custom_scope = _resolve_model_scopes(session, model)

    rows_by_id: dict[Any, Any] = {}
    unloaded_by_id: dict[Any, bool] = {}
    for row in rows:
        row_id, unloaded = _inspect_row(row, pk_attr, column_keys)
        if row_id in rows_by_id:
            continue
        if (
            not unloaded
            and not has_custom_scope
            and not _row_passes_builtin_scopes(row, active_scopes)
        ):
            continue
        rows_by_id[row_id] = row
        unloaded_by_id[row_id] = unloaded

    visible_ids: set[Any] = set()
    unknown_view_ids: list[Any] = []
    for row_id, row in rows_by_id.items():
        if (
            not unloaded_by_id[row_id]
            and not has_custom_scope
            and policy.can(principal, ACTION_VIEW, row)
        ):
            visible_ids.add(row_id)
        elif row_id is not None:
            unknown_view_ids.append(row_id)

    if unknown_view_ids:
        visible_ids.update(
            await _filter_ids(session, policy, principal, ACTION_VIEW, pk_col, unknown_view_ids)
        )

    if not visible_ids:
        return {}

    visible_rows = [(row_id, row) for row_id, row in rows_by_id.items() if row_id in visible_ids]
    result: dict[Any, dict[str, bool]] = {row_id: {} for row_id, _ in visible_rows}

    for action in action_list:
        if action == ACTION_VIEW:
            for row_id, _ in visible_rows:
                result[row_id][action] = True
            continue

        unknown_ids: list[Any] = []
        for row_id, row in visible_rows:
            if not _has_unloaded_columns(row, column_keys) and policy.can(principal, action, row):
                result[row_id][action] = True
            else:
                result[row_id][action] = False
                if row_id is not None:
                    unknown_ids.append(row_id)

        if unknown_ids:
            for allowed_id in await _filter_ids(
                session, policy, principal, action, pk_col, unknown_ids
            ):
                if allowed_id in result:
                    result[allowed_id][action] = True

    return result


async def resolve_can(
    session: AsyncSession,
    policy: ResourcePolicy,
    principal: ResourcePrincipal,
    model: type[Any],
    row: Any,
    actions: Sequence[str] = _DEFAULT_ACTIONS,
) -> dict[str, bool] | None:
    """Resolve *actions* for one in-scope *row*, or ``None`` if not viewable."""
    rows = () if row is None else (row,)
    can_map = await resolve_can_map(session, policy, principal, model, rows, actions=actions)
    if not can_map:
        return None
    return next(iter(can_map.values()))
