"""Single- or multi-tenant, read off an app without trusting any one source.

``tenancy.tenancy_mode`` answers for an app ``create_app`` built. A module can
also be mounted on an app built by hand, or on a child app under a multi-tenant
parent, where that answer is ``SINGLE`` only because nobody was asked. A wrong
``SINGLE`` binds the default tenant and serves its rows to another tenant's
visitors, so everything here that cannot tell says ``MULTI``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

from simple_module_core.access.tenancy import TenancyMode
from simple_module_core.modules.app_state import get_services
from simple_module_db import DEFAULT_TENANT_ID, current_tenant_id, is_valid_tenant_id
from starlette.applications import Starlette

from simple_module_hosting.pipeline._tenant import TenantMiddleware
from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode

_KNOWN_KWARGS: Final = frozenset({"fixed", "header"})
"""The ``TenantMiddleware`` keywords understood here; any other reads as ``MULTI``."""


def tenant_middleware(app: Any) -> Any:
    """The ``TenantMiddleware`` entry of the app's stack, or ``None``.

    Raises on a Starlette app whose stack has no readable shape: finding no
    entry would read as ``SINGLE``. A test double without a stack is
    single-tenant.
    """
    entries = getattr(app, "user_middleware", None)
    if entries is None or any(not hasattr(e, "cls") for e in entries):
        if isinstance(app, Starlette):
            raise RuntimeError(
                "cannot read the app's middleware stack (app.user_middleware), so a "
                "single-tenant app cannot be told from a multi-tenant one. Refusing to "
                "guess: a wrong 'single' leaves every read unfiltered"
            )
        return None
    return next(
        (e for e in entries if isinstance(e.cls, type) and issubclass(e.cls, TenantMiddleware)),
        None,
    )


def recognised_kwargs(entry: Any) -> dict[str, Any] | None:
    """``entry``'s keywords, or ``None`` when it was installed some other way."""
    kwargs = getattr(entry, "kwargs", None)
    if not isinstance(kwargs, Mapping) or getattr(entry, "args", ()):
        return None
    return dict(kwargs) if set(kwargs) <= _KNOWN_KWARGS else None


def warn_if_unrecognised(app: Any, package: str, logger: logging.Logger) -> None:
    """Say so when :func:`detect_mode` answered ``MULTI`` only to be safe."""
    entry = tenant_middleware(app)
    if entry is not None and recognised_kwargs(entry) is None:
        logger.warning(
            "%s: TenantMiddleware was installed with arguments this version does not "
            "recognise (args=%r, kwargs=%r); running multi-tenant so reads stay filtered",
            package,
            getattr(entry, "args", None),
            getattr(entry, "kwargs", None),
        )


def _fixed_tenant(entry: Any) -> str | None:
    return (recognised_kwargs(entry) or {}).get("fixed") if entry else None


def _has_opaque_middleware(app: Any) -> bool:
    """Whether an entry was built by a factory, which may hide a ``TenantMiddleware``."""
    return any(not isinstance(e.cls, type) for e in getattr(app, "user_middleware", None) or ())


def framework_mode(app: Any) -> TenancyMode | None:
    """:func:`tenancy_mode`, or ``None`` for an app ``create_app`` did not build."""
    # By value: a double may carry the plain string.
    if str(tenancy_mode(app)) == TenancyMode.MULTI:
        return TenancyMode.MULTI
    return TenancyMode.SINGLE if get_services(app) is not None else None


def detect_mode(app: Any) -> TenancyMode:
    """``MULTI`` when the app resolves a tenant per request, or might.

    ``TenantMiddleware(fixed=...)`` is a single-tenant app. Unrecognised
    arguments, and a factory-built entry on an app the framework has no answer
    for, count as ``MULTI``.
    """
    entry = tenant_middleware(app)
    framework = framework_mode(app)
    if framework is TenancyMode.MULTI:
        return TenancyMode.MULTI
    if entry is not None:
        return TenancyMode.SINGLE if _fixed_tenant(entry) else TenancyMode.MULTI
    if framework is None and _has_opaque_middleware(app):
        return TenancyMode.MULTI
    return TenancyMode.SINGLE


def tenant_header(app: Any) -> str | None:
    """The header ``TenantMiddleware`` reads, or ``None``.

    Straight off the keywords: :func:`recognised_kwargs` answers ``None`` for an
    unknown one, which would drop the header from a cache key.
    """
    kwargs = getattr(tenant_middleware(app), "kwargs", None)
    header = kwargs.get("header") if isinstance(kwargs, Mapping) else None
    return header or None


def mounted(scope: Mapping[str, Any], own_prefix: str = "") -> bool:
    """Whether the request reached the app through a parent's ``Mount``.

    ``Mount`` keeps the outermost ``root_path`` as ``app_root_path`` and extends
    ``root_path``; a proxy's ``--root-path`` sets no ``app_root_path``.
    ``own_prefix`` is a mount the app made itself, which does not count.
    """
    outer = scope.get("app_root_path")
    if outer is None:
        return False
    return scope.get("root_path", "") != outer + own_prefix.rstrip("/")


def scope_mode(
    app: Any, scope: Mapping[str, Any], stored: TenancyMode, own_prefix: str = ""
) -> TenancyMode:
    """``stored``, unless it says ``SINGLE`` for a mounted app the framework has no answer for.

    The parent may be multi-tenant and nothing visible from the child says
    otherwise, so that is ``MULTI``.
    """
    if stored is TenancyMode.SINGLE and mounted(scope, own_prefix) and framework_mode(app) is None:
        return TenancyMode.MULTI
    return stored


def stray_pins(app: Any) -> str | None:
    """Where the app pins requests to a tenant other than ``DEFAULT_TENANT_ID``, or ``None``."""
    pins: list[tuple[str, str]] = []
    if framework_mode(app) is TenancyMode.SINGLE:
        pins.append(("default_tenant={!r}", single_tenant_id(app)))
    fixed = _fixed_tenant(tenant_middleware(app))
    if fixed is not None:
        pins.append(("TenantMiddleware(fixed={!r})", fixed))
    stray = [shown.format(tenant) for shown, tenant in pins if tenant != DEFAULT_TENANT_ID]
    return " and ".join(stray) or None


def upstream_tenant(request: Any) -> str | None:
    """The tenant something upstream already chose for ``request``, or ``None``.

    ``request.state.tenant_id`` (``TenantMiddleware``'s answer, or a parent
    app's), else one an enclosing layer bound.
    """
    tenant = getattr(request.state, "tenant_id", None)
    if is_valid_tenant_id(tenant):
        return tenant
    bound = current_tenant_id.get()
    return bound if is_valid_tenant_id(bound) else None


def make_private(response: Any) -> None:
    """Take ``response`` out of every shared cache."""
    kept = [
        d.strip()
        for d in response.headers.get("cache-control", "").split(",")
        if d.strip() and d.strip().split("=")[0].lower() not in ("public", "private", "s-maxage")
    ]
    response.headers["Cache-Control"] = ", ".join(["private", *kept])
