"""``ModuleTenancy``: telling a single-tenant app from a multi-tenant one."""

from __future__ import annotations

import inspect
import logging
from types import SimpleNamespace

import pytest
from _module_tenancy_helpers import MOUNTED, created_app, request_for
from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode
from simple_module_hosting.pipeline import _module_tenancy_mode as mode
from simple_module_hosting.pipeline.middleware import TenantMiddleware
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy

SINGLE, MULTI = TenancyMode.SINGLE, TenancyMode.MULTI
shop = ModuleTenancy("shop")


def with_entry(**fields) -> FastAPI:
    app = FastAPI()
    app.user_middleware = [SimpleNamespace(cls=TenantMiddleware, **fields)]
    return app


def test_the_known_keywords_are_the_ones_tenant_middleware_takes():
    params = inspect.signature(TenantMiddleware.__init__).parameters
    taken = {n for n, p in params.items() if p.kind is inspect.Parameter.KEYWORD_ONLY}
    assert taken == mode._KNOWN_KWARGS


@pytest.mark.parametrize("expected", [SINGLE, MULTI])
def test_the_frameworks_answer_is_followed_and_stored(expected):
    app = created_app(expected)
    assert shop.configure(app) is expected
    assert app.state.shop.tenancy is expected
    assert app.state.shop.tenant_header == ("X-Tenant-ID" if expected is MULTI else None)


def test_a_bare_app_is_read_off_its_stack():
    app = FastAPI()
    assert shop.mode_of(app) is SINGLE
    app.add_middleware(TenantMiddleware, header="X-Tenant-ID")
    assert shop.mode_of(app) is MULTI
    fixed = FastAPI()
    fixed.add_middleware(TenantMiddleware, fixed="default")
    assert shop.configure(fixed) is SINGLE
    assert shop.mode_of(fixed) is SINGLE


@pytest.mark.parametrize(
    "fields",
    [
        {"args": (), "kwargs": {"pinned": "default"}},
        {"args": ("default",), "kwargs": {}},
        {"args": ()},
    ],
)
def test_unrecognised_arguments_are_multi_with_a_warning(fields, caplog):
    app = with_entry(**fields)
    with caplog.at_level(logging.WARNING):
        assert shop.configure(app) is MULTI
    assert "does not recognise" in caplog.text


def test_a_factory_built_entry_is_multi_only_without_a_framework_answer():
    def factory(app):
        return TenantMiddleware(app, header="X-Tenant-ID")

    bare = FastAPI()
    bare.add_middleware(factory)
    assert mode.detect_mode(bare) is MULTI
    created = created_app(SINGLE)
    created.add_middleware(factory)
    assert mode.detect_mode(created) is SINGLE


def test_an_unreadable_stack_refuses_to_guess():
    app = FastAPI()
    app.user_middleware = [object()]
    with pytest.raises(RuntimeError, match="Refusing to guess"):
        shop.configure(app)


def test_a_pin_to_another_tenant_is_refused_by_name():
    app = created_app(SINGLE, default="acme")
    app.add_middleware(TenantMiddleware, fixed="beta")
    with pytest.raises(RuntimeError) as exc:
        shop.configure(app)
    assert "default_tenant='acme' and TenantMiddleware(fixed='beta')" in str(exc.value)


def test_a_setting_changed_after_boot_is_warned_about(caplog):
    app = created_app(SINGLE)
    app.state.host = SimpleNamespace(settings=SimpleNamespace(multi_tenant=True))
    with caplog.at_level(logging.WARNING):
        assert shop.configure(app) is SINGLE
    assert "restart" in caplog.text


def test_a_child_app_under_an_unknown_parent_is_multi():
    app = FastAPI()
    assert shop.request_mode(request_for(app)) is SINGLE
    assert shop.request_mode(request_for(app, **MOUNTED)) is MULTI
    # A proxy's root path is not a mount, nor is one the app made itself.
    assert shop.request_mode(request_for(app, root_path="/proxy")) is SINGLE
    assert shop.scope_mode(app, MOUNTED, own_prefix="/child") is SINGLE
    # An app create_app built knows its own answer, mounted or not.
    assert shop.request_mode(request_for(created_app(SINGLE), **MOUNTED)) is SINGLE
