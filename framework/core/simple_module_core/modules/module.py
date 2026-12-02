"""Module lifecycle base class. ``ModuleMeta`` lives in ``module_meta``."""

from __future__ import annotations

from abc import ABC
from collections.abc import Sequence
from importlib import import_module, resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

from simple_module_core.access.permission_catalogue import PermissionCatalogue
from simple_module_core.migrations.data_compatibility import DataCompatibilityIssue
from simple_module_core.modules._module_conventions import (
    get_module_package_name,
    has_conventional_module,
    package_spec,
)
from simple_module_core.modules._request_hooks import RequestHooksMixin
from simple_module_core.modules.module_meta import ModuleMeta

if TYPE_CHECKING:
    from fastapi import APIRouter, FastAPI

    from simple_module_core.access.permissions import PermissionRegistry
    from simple_module_core.access.principals import PrincipalRegistry
    from simple_module_core.access.resources import ResourceTypeRegistry
    from simple_module_core.diagnostics import Diagnostic
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.eventing.invalidation import InvalidationBus
    from simple_module_core.runtime.schedule import ScheduleRegistry
    from simple_module_core.web.audit_links import AuditLinkRegistry
    from simple_module_core.web.design_packs import DesignPackRegistry
    from simple_module_core.web.feature_flags import FeatureFlagRegistry
    from simple_module_core.web.health import HealthRegistry
    from simple_module_core.web.menu import MenuRegistry
    from simple_module_core.web.setup_steps import SetupRegistry
    from simple_module_core.web.spa_mount import SpaMount


class ModuleBase(RequestHooksMixin, ABC):
    """Base class for all modules.

    Subclasses override only the methods they need; routes and locales follow
    package conventions by default. Request-pipeline hooks (public routes, body limits, CSP sources,
    CORS policies, rate limits, middleware, exception handlers) live in
    ``_request_hooks.RequestHooksMixin``. The boot order the host calls them
    in is documented in ``docs/framework/lifecycle.md`` (settings, then the
    declarative registrations in ``_registrations.run_module_registrations``,
    then database, Inertia, middleware, routes, and finally ``on_startup``).
    """

    meta: ModuleMeta
    permissions: type[PermissionCatalogue] | None = None

    def register_settings(self, app: FastAPI) -> None:
        """Load module-specific settings and store on ``app.state``.

        Called before all other registration hooks.
        """

    # ── Service Registration ──────────────────────────────────

    def register_routes(
        self,
        api_router: APIRouter,
        view_router: APIRouter,
    ) -> None:
        """Include conventional ``web.endpoints.{api,views}.router`` when present.

        The host applies prefixes and tags. Override for custom route layouts.
        Import errors inside existing endpoint modules propagate to the caller.
        """
        package = get_module_package_name(self)
        for name, target in (("api", api_router), ("views", view_router)):
            suffix = f"web.endpoints.{name}"
            if has_conventional_module(package, suffix):
                target.include_router(import_module(f"{package}.{suffix}").router)

    def register_admin_routes(self, admin_router: APIRouter) -> None:
        """Load the declared admin router. Explicit overrides remain supported.

        Routes must declare their own guards: the surface grants no permission.
        Legacy admin_view_prefix without a surface keeps the no-op default.
        """
        if self.meta.admin is not None:
            target = self.meta.admin.routes or (
                f"{get_module_package_name(self)}.web.endpoints.admin:router"
            )
            package, separator, name = target.partition(":")
            if not separator or not package or not name:
                raise ValueError("AdminSurface.routes must be python.module:router")
            admin_router.include_router(getattr(import_module(package), name))

    def register_fallback_routes(self, router: APIRouter) -> None:
        """Register last-resort view routes, mounted at ``meta.view_prefix``.

        Called after ordinary module, framework and host routers and static/SPA
        mounts, in dependency order (first match wins). Auth, tenant middleware
        and explicitly declared CSRF dependencies apply as usual. Public paths
        still need ``register_public_routes``. Nothing is discovered by default.
        """

    def register_menu_items(self, registry: MenuRegistry) -> None:
        """Contribute menu items visible in the UI."""

    def register_permissions(self, registry: PermissionRegistry) -> None:
        """Register ``permissions`` when declared; overrides may extend via super()."""
        if self.permissions is not None:
            registry.add_catalogue(self.permissions)

    def register_principal_builder(self, registry: PrincipalRegistry) -> None:
        """Install app-free directory, membership and persisted-role providers.

        Called in both web and worker processes; must not depend on app state.
        """

    def register_feature_flags(self, registry: FeatureFlagRegistry) -> None:
        """Declare feature flags this module exposes."""

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None) -> None:
        """Subscribe to events published by other modules.

        Pass ``app`` explicitly, or ``None`` in workers. Pass it through to handlers
        that need ``app.state.sm.db.session_factory`` to persist on the
        framework's engine instead of building their own.
        """

    def register_invalidations(self, bus: InvalidationBus, app: FastAPI) -> None:
        """Subscribe this module's per-process caches to their channels.

        Handlers may only *forget* (drop a cache entry); the bus has no
        delivery guarantee, so a database write would repeat unpredictably::

            def register_invalidations(self, bus, app):
                bus.subscribe("orders.totals", lambda inv: _TOTALS.pop(inv.key, None))

        Publishing needs no hook — reach the same bus at
        ``request.app.state.sm.invalidation`` from a ``db.on_commit`` callback.
        Cross-process delivery depends on a transport being installed, so every
        cache keeps its TTL as a floor. See ``docs/framework/invalidation.md``.
        """

    def register_health_checks(self, registry: HealthRegistry) -> None:
        """Contribute health checks for the ``/health/ready`` endpoint."""

    def register_setup_steps(self, registry: SetupRegistry) -> None:
        """Declare what this module needs before the install is usable.

        While any required step reports incomplete, ``SetupMiddleware`` serves
        the first-run wizard instead of the app::

            registry.add(SetupStep(id="users.administrator", ...))

        A module that registers nothing never gates the app — that is how an
        external identity provider opts out. See docs/module-authoring.md.

        Called once at boot, in dependency order.
        """

    def register_design_packs(self, registry: DesignPackRegistry) -> None:
        """Declare design packs this module ships for the public site.

        A design pack is a stylesheet that restyles the reader-facing site by
        overriding the base tokens beneath a ``<value>-root`` class. Override
        this hook to make the pack selectable in branding::

            def register_design_packs(self, registry):
                registry.register(DesignPack(value="gca", label="Canopy Atlas"))

        Registering only advertises the pack — the stylesheet itself still
        reaches the bundle through the host's ``styles.css``. Slugs are unique
        across modules; a collision raises at boot. Called once, in dependency
        order.
        """

    def register_audit_links(self, registry: AuditLinkRegistry) -> None:
        """Declare where this module's audited records can be viewed.

        An audit entry stores a model class name and a primary key, which
        tells the reader what changed but gives them no way to open it.
        Override this hook to make your module's rows reachable from the audit
        log::

            def register_audit_links(self, registry):
                registry.register(
                    AuditLink.for_model(
                        User,
                        url_template="/admin/users/{id}/edit",
                        label="User",
                    )
                )

        ``entity_type`` is the **model class name** the rows are audited under
        (``"User"``), not the ``__tablename__`` (``"users_user"``):
        ``snapshot_changes`` records ``type(obj).__name__``, so a table-name
        key silently never matches.
        Registering only supplies the URL — the target route still enforces
        its own permissions, so linking never widens access. Called once at
        boot, in dependency order.
        """

    def register_resource_types(self, registry: ResourceTypeRegistry) -> None:
        """Declare resource types whose rows carry object-level access (GH #526).

        ``registry.register(ResourceType(name="notes.note", policy=...,
        select_by_id=...))`` makes the type's :class:`ResourcePolicy` reachable
        by cross-cutting code such as the ``sharing`` module. Names are dotted
        and unique; a duplicate raises at boot. See
        ``docs/framework/resource-access.md``.
        """

    def register_schedules(self, registry: ScheduleRegistry) -> None:
        """Declare periodic jobs for ``smpy schedule run`` and the opt-in runner."""

    # ── Asset contribution (templates & static files) ─────────

    def template_dirs(self) -> list[Path]:
        """Return Jinja2 template directories this module contributes.

        The host aggregates all modules' template dirs (plus its own) into the
        Jinja2 loader, so templates in ``<module>/templates/`` become resolvable
        from any module. Return an empty list (default) to contribute none.

        Typically ``importlib.resources.files(__package__) / "templates"``.
        """
        return []

    def static_mounts(self) -> dict[str, Path]:
        """Return static file mounts this module contributes.

        Mapping of URL prefix → directory, mounted via ``StaticFiles`` at boot.
        Convention: prefix with ``/modules/<name>/static``. Default: none.
        """
        return {}

    def spa_mounts(self) -> list[SpaMount]:
        """Return legacy client-routed SPAs to serve under a URL prefix.

        Served from ``dist_dir`` with an ``index.html`` deep-link fallback and
        excluded from Inertia link interception. See ``docs/framework/spa-mounts.md``.
        """
        return []

    def locale_dirs(self) -> dict[str, Path]:
        """Return ``{namespace: directory}`` mapping for locale JSON files.

        Discovers ``<package>/locales`` when it exists, using the lowercase last
        package component as namespace. Override for a different directory or
        namespace, or to return an empty mapping and opt out.

        The namespace becomes the key prefix in the merged i18n registry.
        A file ``locales/en.json`` containing ``{"browse": {"title": "X"}}``
        becomes the key ``products.browse.title`` at runtime.

        The package name, not ``ModuleMeta.name``, is the namespace.
        """
        package = get_module_package_name(self)
        spec = package_spec(package)
        if spec is None or spec.submodule_search_locations is None:
            return {}
        directory = Path(str(resources.files(package) / "locales"))
        return {package.rsplit(".", 1)[-1].lower(): directory} if directory.is_dir() else {}

    def db_extensions(self) -> list[str]:
        """Postgres extensions this module needs (``["ltree", "pg_trgm"]``).

        Names match ``^[a-z][a-z0-9_-]*$``. ``ensure_db_extensions`` creates them
        before migrations run; on SQLite that raises (doctor SM029 warns early).
        """
        return []

    # ── Lifecycle ─────────────────────────────────────────────

    def doctor_diagnostics(self, database_url: str) -> Sequence[Diagnostic]:
        """Optional read-only checks of deployment configuration for Doctor."""
        return ()

    async def check_data_compatibility(self, db: Any) -> Sequence[DataCompatibilityIssue]:
        """Read-only upgrade checks before settings hydration and module startup.

        Report semantic state, never demand an upstream Alembic revision id:
        scaffolded hosts own their histories and may port an equivalent step.
        """
        return ()

    async def on_startup(self, app: FastAPI) -> None:
        """Called after all modules are registered, during app startup."""

    async def on_shutdown(self, app: FastAPI) -> None:
        """Called during app shutdown."""


__all__ = ["ModuleBase", "ModuleMeta"]
