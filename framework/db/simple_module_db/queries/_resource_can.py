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

from simple_module_db.models.mixins import MultiTenantMixin, SoftDeleteMixin
from simple_module_db.scoping._builtin_scopes import tenant_scope
from simple_module_db.scoping.tenancy import current_tenant_id, is_all_tenants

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


def _single_pk(model: type[Any]) -> tuple[str, Any]:
    mapper = inspect(model)
    if len(mapper.primary_key) != 1:
        raise ValueError(f"{model.__name__} must have a single-column primary key")
    pk_col = mapper.primary_key[0]
    pk_attr = mapper.get_property_by_column(pk_col).key
    return pk_attr, getattr(model, pk_attr)


def _row_in_scope(model: type[Any], row: Any, session: AsyncSession) -> bool:
    """Apply built-in soft-delete and tenant scopes before trusting ``policy.can``."""
    if issubclass(model, SoftDeleteMixin) and getattr(row, "is_deleted", False):
        return False
    if issubclass(model, MultiTenantMixin) and not is_all_tenants():
        tid = current_tenant_id.get()
        if tid is None:
            if tenant_scope.requires_context(session.sync_session):
                raise tenant_scope.missing_error(model.__name__, "read")
            return getattr(row, "tenant_id", None) is None
        return getattr(row, "tenant_id", None) == tid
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

    Pass *rows* loaded under the active tenant and soft-delete scope. Built-in
    ``SoftDeleteMixin`` and ``MultiTenantMixin`` scopes are checked before the
    ``policy.can`` fast path, and ``ACTION_VIEW`` is checked first so any row
    *principal* cannot view is omitted (preserving the 404-vs-403 invariant).
    Fallback ``policy.filter`` queries are chunked (at most one query per
    action per chunk). Output is strictly ``dict[str, bool]`` over *actions* —
    UI hints only; server-side ``RequiresResource`` remains mandatory.
    """
    action_list = _normalize_actions(actions)
    pk_attr, pk_col = _single_pk(model)
    if not rows:
        return {}

    rows_by_id: dict[Any, Any] = {}
    for row in rows:
        row_id = getattr(row, pk_attr)
        if row_id not in rows_by_id and _row_in_scope(model, row, session):
            rows_by_id[row_id] = row

    visible_ids: set[Any] = set()
    unknown_view_ids: list[Any] = []
    for row_id, row in rows_by_id.items():
        if policy.can(principal, ACTION_VIEW, row):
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
            if policy.can(principal, action, row):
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
