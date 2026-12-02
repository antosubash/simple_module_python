"""Feature flag registry — modules declare toggleable features.

Overrides live at two scopes:

* **system** — applies to every request unless a tenant override exists
* **tenant** — applies only when ``is_enabled`` is called with a matching
  ``tenant_id``; a per-tenant value beats the system override

Resolution order: tenant override > system override > definition default.

Consumers check a flag inside a FastAPI endpoint via ``is_flag_enabled``,
``flag_enabled``, ``require_flag``, or the ``@feature_flag`` decorator —
all tenant-aware using the resolved request tenant or the single-tenant
install's ID. Every helper accepts either a
``FeatureFlagDefinition`` (preferred: pass the constant you registered) or
the raw flag name.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request

from simple_module_core.access.tenancy import request_tenant_id


@dataclass(frozen=True)
class FeatureFlagDefinition:
    """A feature that can be toggled on/off at runtime."""

    name: str
    description: str = ""
    default_enabled: bool = False
    description_key: str = ""
    """Catalog key for ``description``; empty or unresolved keeps the literal."""


class FeatureFlagRegistry:
    """In-memory registry of flag definitions and their resolved overrides."""

    def __init__(self) -> None:
        self._flags: dict[str, FeatureFlagDefinition] = {}
        self._system_overrides: dict[str, bool] = {}
        self._tenant_overrides: dict[tuple[str, str], bool] = {}

    def add(self, flag: FeatureFlagDefinition) -> None:
        self._flags[flag.name] = flag

    def is_enabled(self, name: str, tenant_id: str | None = None) -> bool:
        if tenant_id is not None:
            tenant_value = self._tenant_overrides.get((name, tenant_id))
            if tenant_value is not None:
                return tenant_value
        if name in self._system_overrides:
            return self._system_overrides[name]
        flag = self._flags.get(name)
        return flag.default_enabled if flag else False

    def set_override(self, name: str, enabled: bool, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._system_overrides[name] = enabled
        else:
            self._tenant_overrides[(name, tenant_id)] = enabled

    def clear_override(self, name: str, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._system_overrides.pop(name, None)
        else:
            self._tenant_overrides.pop((name, tenant_id), None)

    def clear_tenant_overrides(self, tenant_id: str) -> None:
        """Forget every override for a deleted tenant, including unknown flags."""
        self._tenant_overrides = {
            key: value for key, value in self._tenant_overrides.items() if key[1] != tenant_id
        }

    def replace_overrides(
        self, system: dict[str, bool], tenants: dict[tuple[str, str], bool]
    ) -> None:
        """Replace a complete DB snapshot, removing overrides absent from it."""
        self._system_overrides = dict(system)
        self._tenant_overrides = dict(tenants)

    def tenant_override(self, name: str, tenant_id: str) -> bool | None:
        """Return the per-tenant override for ``(name, tenant_id)`` if set, else None."""
        return self._tenant_overrides.get((name, tenant_id))

    def system_override(self, name: str) -> bool | None:
        """Return the system-level override for ``name`` if set, else None."""
        return self._system_overrides.get(name)

    @property
    def all_flags(self) -> list[FeatureFlagDefinition]:
        return list(self._flags.values())


def flag_name(flag: FeatureFlagDefinition | str) -> str:
    """Return the string flag key for a ``FeatureFlagDefinition`` or raw name."""
    return flag.name if isinstance(flag, FeatureFlagDefinition) else flag


def is_flag_enabled(request: Request, flag: FeatureFlagDefinition | str) -> bool:
    """Return whether ``flag`` is enabled for this request's tenant context.

    Reads the registry from ``request.app.state.sm.feature_flags`` and the
    tenant from the resolved request or the single-tenant install's ID.
    An unresolved multi-tenant request falls back to the system value or the
    definition default.
    """
    registry: FeatureFlagRegistry = request.app.state.sm.feature_flags
    return registry.is_enabled(flag_name(flag), tenant_id=request_tenant_id(request))


def flag_enabled(flag: FeatureFlagDefinition | str) -> Callable[[Request], bool]:
    """FastAPI dep factory — yields ``True`` when the flag is on.

    Usage::

        async def handler(
            on: Annotated[bool, Depends(flag_enabled(FLAG_NEW_UI))],
        ) -> ...:
            if on: ...
    """

    def _dep(request: Request) -> bool:
        return is_flag_enabled(request, flag)

    return _dep


def require_flag(flag: FeatureFlagDefinition | str) -> Callable[[Request], None]:
    """FastAPI dep factory — raises 404 when the flag is off.

    Gate an entire endpoint behind a flag::

        @router.post(
            "/bulk",
            dependencies=[Depends(require_flag(FLAG_BULK_IMPORT))],
        )
        async def bulk_import(...): ...
    """

    def _dep(request: Request) -> None:
        if not is_flag_enabled(request, flag):
            raise HTTPException(status_code=404, detail="Feature not available")

    return _dep


def feature_flag(
    flag: FeatureFlagDefinition | str,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator — gates an endpoint behind a flag, 404s when off.

    Attribute-style alternative to ``Depends(require_flag(...))``: apply
    directly to the handler. The decorated function must accept a
    ``request: Request`` parameter (FastAPI injects it automatically).

    For new code prefer ``Depends(require_flag(...))`` — it's the standard
    FastAPI pattern, composes with ``dependencies=[]``, and avoids any
    per-request signature inspection. The decorator stays for sites that
    already use it.

    Usage::

        @router.post("/bulk")
        @feature_flag(FLAG_BULK_IMPORT)
        async def bulk_import(request: Request, payload: Payload): ...
    """
    name = flag_name(flag)

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        sig = inspect.signature(fn, eval_str=True)
        request_param = next(
            (p.name for p in sig.parameters.values() if p.annotation is Request),
            None,
        )
        if request_param is None:
            raise TypeError(
                f"@feature_flag({name!r}): {fn.__qualname__} must declare a "
                f"'request: Request' parameter for the decorator to read tenant state"
            )

        # Pre-compute the request param's positional index so the wrapper
        # avoids a ``sig.bind`` call per request — sig.bind allocates a
        # BoundArguments object and walks every parameter, which is
        # measurable on hot endpoints under load.
        positional_params = [
            p.name
            for p in sig.parameters.values()
            if p.kind
            in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        try:
            request_index: int | None = positional_params.index(request_param)
        except ValueError:
            request_index = None

        def _resolve_request(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Request:
            if request_param in kwargs:
                return kwargs[request_param]
            if request_index is not None and request_index < len(args):
                return args[request_index]
            # Fallback for unusual call shapes (kw-only, partial application).
            return sig.bind(*args, **kwargs).arguments[request_param]

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                request = _resolve_request(args, kwargs)
                if not is_flag_enabled(request, name):
                    raise HTTPException(status_code=404, detail="Feature not available")
                return await fn(*args, **kwargs)

            return async_wrapper

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            request = _resolve_request(args, kwargs)
            if not is_flag_enabled(request, name):
                raise HTTPException(status_code=404, detail="Feature not available")
            return fn(*args, **kwargs)

        return sync_wrapper

    return decorator
