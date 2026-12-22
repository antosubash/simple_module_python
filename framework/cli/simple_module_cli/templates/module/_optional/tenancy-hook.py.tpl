    def register_permissions(self, registry: PermissionRegistry) -> None:
        super().register_permissions(registry)
        # The first user of a new organisation is its owner: map the tenant
        # roles to this module's permissions so they can use it at once.
        # Members may only look. See docs/framework/multi-tenancy.md.
        registry.map_role(tenant_role(TenantRole.MEMBER), [Permissions.VIEW])
        for role in (TenantRole.ADMIN, TenantRole.OWNER):
            registry.map_role(tenant_role(role), list(Permissions))

