"""Opt-in write allowlist for shared demo accounts (#1216).

By default ``demo_read_only`` blocks every unsafe HTTP method for demo
principals. Hosts and modules that want an interactive sandbox (for example,
letting visitors submit annotations in one sandbox campaign while keeping admin
and settings read-only) can register route rules or async/sync predicates on
``app.state.users.demo_write_allowlist`` via :func:`allow_demo_write` or
:func:`allow_demo_write_predicate`.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import routing as fastapi_routing
from starlette.requests import Request
from starlette.routing import Match, get_route_path

_INCLUDED_ROUTER_TYPE: type[Any] | tuple[type[Any], ...] = getattr(
    fastapi_routing, "_IncludedRouter", ()
)

if TYPE_CHECKING:
    from auth.contracts.schemas import UserContext
    from fastapi import FastAPI
    from starlette.types import Scope

DemoWritePredicate = Callable[["Request", "UserContext"], bool | Awaitable[bool]]


@dataclass(frozen=True, slots=True)
class DemoWriteRule:
    method: str
    pattern: re.Pattern[str]


class DemoWriteAllowlist:
    """Registry of route patterns and predicates exempt from demo read-only refusal."""

    def __init__(self) -> None:
        self._rules: list[DemoWriteRule] = []
        self._predicates: list[DemoWritePredicate] = []
        self.has_predicate_middleware: bool = False

    @property
    def has_predicates(self) -> bool:
        return bool(self._predicates)

    def add_route(self, method: str, pattern: str | re.Pattern[str]) -> None:
        normalized = method.strip().upper()
        if not normalized:
            raise ValueError("HTTP method must be a non-empty string (or '*')")
        compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
        self._rules.append(DemoWriteRule(method=normalized, pattern=compiled))

    def add_predicate(self, predicate: DemoWritePredicate) -> None:
        if not callable(predicate):
            raise TypeError("predicate must be callable")
        self._predicates.append(predicate)

    def matches_route(self, method: str, route_path: str) -> bool:
        if not self._rules:
            return False
        # Never allow dot-segment traversal paths to match a regex rule.
        if ".." in route_path.split("/"):
            return False
        upper = method.upper()
        return any(
            rule.method in ("*", upper) and rule.pattern.fullmatch(route_path) is not None
            for rule in self._rules
        )

    async def allows_principal(self, request: Request, principal: UserContext) -> bool:
        if ".." in get_route_path(request.scope).split("/"):
            return False
        for predicate in self._predicates:
            result = predicate(request, principal)
            if inspect.isawaitable(result):
                result = await result
            if result:
                return True
        return False


def _allowlist_for(app: FastAPI) -> DemoWriteAllowlist:
    state = getattr(app.state, "users", None)
    if state is None or not hasattr(state, "demo_write_allowlist"):
        raise RuntimeError(
            "users module state is not initialized on app.state.users; "
            "register demo write allowlist rules after UsersModule.register_settings"
        )
    return state.demo_write_allowlist


def allow_demo_write(app: FastAPI, method: str, pattern: str | re.Pattern[str]) -> None:
    """Allow demo writes for ``method`` (or ``'*'``) on paths matching ``pattern``."""
    _allowlist_for(app).add_route(method, pattern)


def allow_demo_write_predicate(app: FastAPI, predicate: DemoWritePredicate) -> None:
    """Allow demo writes when ``predicate(request, principal)`` returns truthy."""
    _allowlist_for(app).add_predicate(predicate)


def _isolated_probe_scope(scope: Scope, child_scope: Scope | None = None) -> Scope:
    probe: Scope = dict(scope)
    if "fastapi" in scope and isinstance(scope["fastapi"], dict):
        probe["fastapi"] = dict(scope["fastapi"])
    if child_scope:
        for key, value in child_scope.items():
            if key == "fastapi" and isinstance(value, dict):
                probe["fastapi"] = {**probe.get("fastapi", {}), **value}
            else:
                probe[key] = value
    return probe


def _descend_mount(route: Any, probe_scope: Scope) -> tuple[dict[str, Any], Any, bool] | None:
    base_app = getattr(route, "_base_app", None) or getattr(route, "app", None)
    mounted_routes = getattr(route, "routes", None)
    if not mounted_routes:
        mounted_routes = getattr(getattr(base_app, "router", None), "routes", None)
    if not mounted_routes:
        return None
    # FastAPI.__call__ replaces scope["root_path"] when a mounted child app sets root_path.
    child_root_path = getattr(base_app, "root_path", "")
    child_scope = {**probe_scope, "root_path": child_root_path} if child_root_path else probe_scope
    inner_params, inner_route, _ = _match_routes(mounted_routes, child_scope)
    merged_params = {**probe_scope.get("path_params", {}), **inner_params}
    return merged_params, inner_route if inner_route is not None else route, True


def _match_routes(routes: Any, scope: Scope) -> tuple[dict[str, Any], Any, bool]:
    for route in routes:
        probe = _isolated_probe_scope(scope)
        if _INCLUDED_ROUTER_TYPE and isinstance(route, _INCLUDED_ROUTER_TYPE):
            dispatch_match, _ = route.matches(probe)
            if dispatch_match != Match.FULL:
                continue
            match, child_scope, matched_route, route_context = route._match(probe)
            if match != Match.FULL:
                continue
            next_probe = _isolated_probe_scope(probe, child_scope)
            if isinstance(matched_route, _INCLUDED_ROUTER_TYPE):
                return _match_routes((matched_route,), next_probe)
            mounted = _descend_mount(matched_route, next_probe)
            if mounted is not None:
                return mounted
            params = dict(next_probe.get("path_params") or {})
            return params, route_context or matched_route, False

        match, child_scope = route.matches(probe)
        if match != Match.FULL:
            continue
        next_probe = _isolated_probe_scope(probe, child_scope)
        mounted = _descend_mount(route, next_probe)
        if mounted is not None:
            return mounted
        return dict(next_probe.get("path_params") or {}), route, False
    return {}, None, False


def match_route(scope: Scope) -> tuple[dict[str, Any], Any, bool]:
    """Match FastAPI's router on an isolated copy of ``scope``."""
    app = scope.get("app")
    routes = getattr(getattr(app, "router", None), "routes", None)
    if not routes:
        return {}, None, False
    return _match_routes(routes, scope)


def build_predicate_request(scope: Scope, *, path_params: dict[str, Any] | None = None) -> Request:
    """Build a metadata-only Request carrying matched path params and route path."""
    if path_params is None:
        path_params, _, _ = match_route(scope)
    predicate_scope: Scope = dict(scope)
    predicate_scope["path_params"] = path_params
    predicate_scope["state"] = {
        **scope.get("state", {}),
        "demo_route_path": get_route_path(scope),
    }
    return Request(predicate_scope)
