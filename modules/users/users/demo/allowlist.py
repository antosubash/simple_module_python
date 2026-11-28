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
from typing import TYPE_CHECKING

from starlette.routing import get_route_path

if TYPE_CHECKING:
    from auth.contracts.schemas import UserContext
    from fastapi import FastAPI
    from starlette.requests import Request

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
