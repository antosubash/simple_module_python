"""One module's tenancy: which tenant a request runs in, and a guard that one is bound.

``require_tenant()`` is enough for a module that only ever runs in an app
``create_app`` built. ``ModuleTenancy`` is for a distributed module that cannot
assume that, or that wants every statement on its tables to fail when no tenant
is bound, on single-tenant apps too::

    tenancy = ModuleTenancy("events", state_attr="sm_events")
    router = APIRouter(dependencies=[Depends(tenancy.bind_admin)])

    async def on_startup(self, app):
        tenancy.configure(app)
        tenancy.install_guard(app.state.sm.db.sync_session_class, Base)

* On a single-tenant app everything runs in ``DEFAULT_TENANT_ID``, where the
  module's migrations put existing rows.
* On a multi-tenant app it runs in the tenant the framework resolved. With none,
  ``bind_admin`` refuses and ``bind_public`` answers as for a missing page;
  neither falls back to the default.
* A tenant something upstream already resolved always wins over the mode, so a
  wrong mode binds the right tenant or none, never the default.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Generator, Mapping
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException, Request
from simple_module_core.access.tenancy import TenancyMode
from simple_module_core.access.tenant_required import TENANT_REQUIRED_DETAIL
from simple_module_db import (
    DEFAULT_TENANT_ID,
    TenantIsolationError,
    current_tenant_id,
    is_valid_tenant_id,
    tenant_context,
)

from simple_module_hosting.pipeline import _module_tenancy_guard as _guard
from simple_module_hosting.pipeline import _module_tenancy_mode as _mode
from simple_module_hosting.pipeline._module_tenancy_guard import TenantUnboundError
from simple_module_hosting.pipeline._module_tenancy_mode import (
    detect_mode,
    tenant_header,
    upstream_tenant,
)
from simple_module_hosting.pipeline._tenant import merge_vary
from simple_module_hosting.pipeline.tenancy import tenant_vary as recorded_vary

TENANT_REQUIRED = TENANT_REQUIRED_DETAIL


def _tenant_required(_detail: str) -> Exception:
    return HTTPException(status_code=403, detail=TENANT_REQUIRED)


def _not_found() -> Exception:
    return HTTPException(status_code=404, detail="Not found")


class ModuleTenancy:
    """The tenant rules of one module. Build it once, at import time."""

    def __init__(
        self,
        package: str,
        *,
        state_attr: str | None = None,
        require_user: bool = True,
        on_required: Callable[[str], Exception] = _tenant_required,
        on_not_found: Callable[[], Exception] = _not_found,
    ) -> None:
        """
        ``package`` names the module in messages and in its cross-tenant tag.
        ``state_attr`` is where its services live on ``app.state`` (default:
        ``package``). ``require_user`` answers 401 to an anonymous request on
        the admin surface of a multi-tenant app. ``on_required(detail)`` and
        ``on_not_found()`` build the errors for a request with no tenant.
        """
        self.package = package
        self.all_tenants_option = f"{package}_all_tenants"
        self._state_attr = state_attr or package
        self._mode_attr = f"_{package}_tenancy_mode"
        self._source_attr = f"{package}_tenant_from_request"
        self._require_user = require_user
        self._on_required = on_required
        self._on_not_found = on_not_found
        self._logger = logging.getLogger(f"{self._state_attr}.tenancy")

    # --- mode ----------------------------------------------------------------

    def configure(self, app: Any) -> TenancyMode:
        """Detect the mode once, in ``on_startup``, and store it for later requests.

        Stored as ``tenancy`` (with ``tenant_header``) on the module's services.
        Raises when the app pins requests to a tenant other than
        ``DEFAULT_TENANT_ID``, where the module's rows and jobs are not.
        """
        stray = _mode.stray_pins(app)
        if stray is not None:
            raise RuntimeError(
                f"{self.package}: the host pins every request to {stray}, but {self.package} "
                f"runs a single-tenant host in {DEFAULT_TENANT_ID!r}. Unset default_tenant and "
                f"any TenantMiddleware(fixed=...), set them to {DEFAULT_TENANT_ID!r}, or turn "
                "multi_tenant on"
            )
        mode = detect_mode(app)
        _mode.warn_if_unrecognised(app, self.package, self._logger)
        services = getattr(app.state, self._state_attr, None)
        if services is not None:
            services.tenancy = mode
            services.tenant_header = tenant_header(app)
        else:
            setattr(app.state, self._mode_attr, mode)
        host = getattr(getattr(app.state, "host", None), "settings", None)
        if getattr(host, "multi_tenant", False) is True and mode is TenancyMode.SINGLE:
            self._logger.warning(
                "%s: the host setting multi_tenant is on but the middleware stack has no "
                "TenantMiddleware, so %s runs single-tenant. The stack is built once, when "
                "the process starts: restart it to apply the setting",
                self.package,
                self.package,
            )
        return mode

    def mode_of(self, app: Any) -> TenancyMode:
        """The stored mode, or a fresh detection before :meth:`configure` has run."""
        services = getattr(app.state, self._state_attr, None)
        for mode in (
            getattr(services, "tenancy", None),
            getattr(app.state, self._mode_attr, None),
        ):
            if isinstance(mode, TenancyMode):
                return mode
        return detect_mode(app)

    def scope_mode(self, app: Any, scope: Mapping[str, Any], own_prefix: str = "") -> TenancyMode:
        """The mode for one ASGI scope: ``MULTI`` for a child app under an unknown parent.

        ``own_prefix`` is the path of a mount the app made itself.
        """
        return _mode.scope_mode(app, scope, self.mode_of(app), own_prefix)

    def request_mode(self, request: Any) -> TenancyMode:
        """:meth:`scope_mode` for a ``Request``."""
        return self.scope_mode(request.app, getattr(request, "scope", None) or {})

    # --- which tenant --------------------------------------------------------

    def resolve_public(self, request: Any) -> str | None:
        """The anonymous surface's tenant, or ``None``."""
        tenant = upstream_tenant(request)
        if tenant is None and self.request_mode(request) is TenancyMode.SINGLE:
            return DEFAULT_TENANT_ID
        return tenant

    def resolve_admin(self, request: Any) -> str:
        """The signed-in surface's tenant; 401 or ``on_required`` when there is none."""
        if (
            self._require_user
            and self.mode_of(request.app) is TenancyMode.MULTI
            and getattr(request.state, "user", None) is None
        ):
            raise HTTPException(status_code=401, detail="Not authenticated")
        tenant = self.resolve_public(request)
        if tenant is None:
            raise self._on_required(
                "no organisation is active for this account; pick one (or have an "
                f"administrator assign one) before using {self.package} on a multi-tenant host"
            )
        return tenant

    def from_request(self, request: Any) -> bool:
        """Whether something request-specific chose this public request's tenant.

        True even when it chose the default tenant: a shared cache must then not
        serve the answer to others. True as well when :meth:`note_source` never ran.
        """
        return getattr(request.state, self._source_attr, True) is not False

    def note_source(self, request: Any) -> None:
        """Record the answer to :meth:`from_request`; call it before binding with :meth:`scope`."""
        sources = (getattr(request.state, "tenant_id", None), current_tenant_id.get())
        # ``fixed`` pins every request to one tenant: nothing request-specific chose it.
        pinned = getattr(request.state, "tenant_source", None) == "fixed"
        setattr(
            request.state, self._source_attr, not pinned and any(s is not None for s in sources)
        )

    # --- binding -------------------------------------------------------------

    @contextmanager
    def scope(self, tenant_id: str) -> Generator[str]:
        """Bind ``tenant_id`` for the block.

        Unlike ``tenant_context`` it refuses to replace a *different* tenant with
        ``TenantIsolationError``. A caller that needs a second one opens a second
        scope, and a second session, after this one closes.
        """
        if not is_valid_tenant_id(tenant_id):
            raise ValueError(f"not a valid tenant id: {tenant_id!r}")
        current = current_tenant_id.get()
        if current is not None and current != tenant_id:
            raise TenantIsolationError(
                f"cannot bind tenant {tenant_id!r} inside a scope bound to {current!r}"
            )
        with tenant_context(tenant_id):
            yield tenant_id

    def bound(self) -> str:
        """The tenant this code runs in; ``TenantUnboundError`` when there is none."""
        tenant = current_tenant_id.get()
        if tenant is None:
            raise TenantUnboundError(f"no tenant is bound for this {self.package} operation")
        return tenant

    async def bind_admin(self, request: Request) -> AsyncIterator[str]:
        """Router dependency for the signed-in surface. List it **before** ``get_db``:
        the session has to commit while the tenant is still bound."""
        with self.scope(self.resolve_admin(request)) as tenant:
            yield tenant

    async def bind_public(self, request: Request) -> AsyncIterator[str]:
        """Router dependency for the anonymous surface; ``on_not_found`` without a tenant."""
        self.note_source(request)
        tenant = self.resolve_public(request)
        if tenant is None:
            raise self._on_not_found()
        with self.scope(tenant):
            yield tenant

    # --- shared caches -------------------------------------------------------

    def request_vary(self, request: Any) -> tuple[str, ...]:
        """The request headers that picked this public response's tenant.

        Empty for a single-tenant app serving its default tenant. Otherwise the
        session cookie and the tenant header, plus what the framework recorded.
        """
        single = self.request_mode(request) is TenancyMode.SINGLE
        if single and upstream_tenant(request) in (None, DEFAULT_TENANT_ID):
            return ()
        header = tenant_header(request.app)
        known = ("Cookie", header) if header else ("Cookie",)
        return tuple(dict.fromkeys(known + recorded_vary(request)))

    def vary_on_tenant(self, response: Any, request: Any) -> Any:
        """Add :meth:`request_vary` to the response's ``Vary``.

        An app detected ``SINGLE`` that serves another tenant cannot name what
        picked it, so its response is also marked ``private``.
        """
        vary = merge_vary(response.headers.get("vary"), self.request_vary(request))
        if vary:
            response.headers["Vary"] = vary
        tenant = upstream_tenant(request)
        if self.mode_of(request.app) is TenancyMode.SINGLE and tenant not in (
            None,
            DEFAULT_TENANT_ID,
        ):
            _mode.make_private(response)
        return response

    # --- the guard -----------------------------------------------------------

    def all_tenants(self, stmt: Any) -> Any:
        """Tag ``stmt`` as a deliberate cross-tenant read, past :meth:`install_guard`.

        It only passes the guard: the framework's own filter still applies when a
        tenant is bound, and strict isolation still needs its ``all_tenants()``.
        """
        return stmt.execution_options(**{self.all_tenants_option: True})

    def install_guard(self, session_class: Any, base: type) -> None:
        """Refuse ORM work on ``base``'s tenant-owned models with no tenant bound.

        Strict isolation does this on a multi-tenant app; the guard does it on a
        single-tenant one too, where an unbound read returns every row. It sees
        ORM statements and flushes only: Core statements over ``__table__`` and
        ``text()`` need their own ``tenant_id`` predicate. Idempotent.
        """
        _guard.install(session_class, base, package=self.package, option=self.all_tenants_option)

    def is_guarded(self, session_class: Any) -> bool:
        """Whether :meth:`install_guard` ran on this session class."""
        return _guard.is_guarded(session_class, self.package)


__all__ = [
    "TENANT_REQUIRED",
    "ModuleTenancy",
    "TenantUnboundError",
    "detect_mode",
    "tenant_header",
    "upstream_tenant",
]
