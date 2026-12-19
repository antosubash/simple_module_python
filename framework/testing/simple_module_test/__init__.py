"""Shared pytest fixtures and helpers for SimpleModule module authors.

Install with ``pip install simple_module_test[dev]`` (or add it to
``[project.optional-dependencies].dev`` of your module). The pytest plugin
registers its fixtures automatically via the ``pytest11`` entry_point — no
imports needed in your test files.

Primary exports:

* :class:`FakeEventBus` — records every ``publish``/``publish_nowait`` call
  so tests can assert on emitted events without wiring real subscribers.
* :func:`build_test_app` — return a minimal FastAPI app loading one or more
  modules in dependency order, registering module settings by default
  (pass ``register_settings=False`` to skip).
* :func:`inertia_page` / :class:`InertiaPage` — parse an Inertia document or
  ``X-Inertia`` response into fluent prop assertions and partial/deferred reloads.
* :func:`inertia_headers` — default ``X-Inertia-Version`` header for clients.
* :func:`assert_module_layout` — enforce standard package and test directories.

The pytest plugin auto-registers these fixtures (no imports needed):
``fake_event_bus``, ``build_test_app``, ``settings``, ``db_state``,
``engine``, ``db_session``, ``app``, ``client``, and ``authenticated_client``.
``redis_server`` starts a throwaway ``redis-server`` for the tests that need a
real broker (cross-worker cache invalidation) and skips when the binary is absent.
See ``simple_module_test.plugin`` (and ``simple_module_test.app.fixtures``) for
their definitions. ``authenticated_client`` additionally requires the ``users``
module to be installed — it seeds an admin via ``users.core.bootstrap``.
``tenant_client`` (``users`` + ``tenants``) is a factory yielding a client signed
in as an ``owner``/``admin``/``member`` of a real tenant — see
``simple_module_test.web.tenant_client``. ``oidc_test_issuer`` is an in-process
OpenID Connect issuer (:class:`OidcTestIssuer`: signing key, JWKS, discovery
document and ``sign(claims)``) for testing an OIDC sign-in without an IdP.
"""

from simple_module_test.app.app_factory import build_test_app
from simple_module_test.app.layout import assert_module_layout
from simple_module_test.app.routes import effective_route_paths
from simple_module_test.app.schedules import run_schedule
from simple_module_test.app.waiting import wait_for, wait_for_sync
from simple_module_test.fakes.clock import TestClock
from simple_module_test.fakes.fake_events import FakeEventBus, RecordedEvent
from simple_module_test.fakes.feature_flags import FlagOverrides
from simple_module_test.fakes.mail import CapturedMail
from simple_module_test.fakes.oidc_issuer import OidcTestIssuer
from simple_module_test.fakes.tasks import CapturedTasks, RecordedTaskCall
from simple_module_test.web.inertia import inertia_headers
from simple_module_test.web.inertia_page import InertiaPage, inertia_page
from simple_module_test.web.session_cookie import forge_session_cookie
from simple_module_test.web.tenant_client import TenantClient

__all__ = [
    "CapturedMail",
    "CapturedTasks",
    "FakeEventBus",
    "FlagOverrides",
    "InertiaPage",
    "OidcTestIssuer",
    "RecordedEvent",
    "RecordedTaskCall",
    "TenantClient",
    "TestClock",
    "assert_module_layout",
    "build_test_app",
    "effective_route_paths",
    "forge_session_cookie",
    "inertia_headers",
    "inertia_page",
    "run_schedule",
    "wait_for",
    "wait_for_sync",
]
