"""Placeholders that make the sample module tenant-scoped (see ``create_module(tenancy=)``)."""

from __future__ import annotations

from pathlib import Path


def tenancy_substitutions(base_root: Path, *, tenancy: bool) -> dict[str, str]:
    """Placeholders that turn the sample module tenant-scoped; identity when off."""
    return {
        "{{MIXIN_IMPORTS}}": "AuditMixin, MultiTenantMixin" if tenancy else "AuditMixin",
        "{{MODEL_MIXINS}}": "AuditMixin, MultiTenantMixin" if tenancy else "AuditMixin",
        "{{TENANCY_IMPORT}}": (
            "from simple_module_hosting.pipeline.tenancy import require_tenant\n" if tenancy else ""
        ),
        "{{ROUTER_DEPENDENCIES}}": "dependencies=[Depends(require_tenant())]" if tenancy else "",
        "{{TENANCY_MODULE_IMPORT}}": (
            "from simple_module_core.access.permissions import PermissionRegistry\n"
            "from simple_module_core.access.tenancy import TenantRole, tenant_role\n"
            if tenancy
            else ""
        ),
        "{{TENANCY_HOOK}}": (
            (base_root / "_optional" / "tenancy-hook.py.tpl").read_text(encoding="utf-8")
            if tenancy
            else ""
        ),
    }
