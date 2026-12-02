from __future__ import annotations


async def test_module_registers_resolver(app):
    from tenants.resolution.resolver import resolve_tenant

    assert app.state.tenant_resolver is resolve_tenant
    assert app.state.tenants.entitlements is not None
    assert callable(app.state.active_tenants)


async def test_active_tenants_lists_only_active(app):
    from simple_module_core.access.tenancy import active_tenants
    from tenants.core.constants import TenantStatus
    from tenants.models import Tenant

    async with app.state.sm.db.session_factory() as db:
        db.add(Tenant(id="t-b", slug="b", name="B", status=TenantStatus.ACTIVE))
        db.add(Tenant(id="t-a", slug="a", name="A", status=TenantStatus.ACTIVE))
        db.add(Tenant(id="t-off", slug="off", name="Off", status=TenantStatus.SUSPENDED))
        await db.commit()

    ids = await active_tenants(app)
    assert ids == ["t-a", "t-b"]
