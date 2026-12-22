"""SM041: modules sharing a route prefix, view prefix or permission key."""

from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.diagnostics import DiagnosticLevel, ModuleDiagnostics
from simple_module_core.diagnostics._collisions import (
    check_permission_collisions,
    permission_key_collisions,
)


def _module(name: str, *, route="", view="", admin="", permissions=()):
    class _M(ModuleBase):
        meta = ModuleMeta(name=name, route_prefix=route, view_prefix=view, admin_view_prefix=admin)

        def register_permissions(self, registry):
            for key in permissions:
                registry.add(key)

    return _M()


def _sm041(*modules):
    """Static (ModuleDiagnostics) plus doctor's permission check: what ``make doctor`` reports."""
    static = [d for d in ModuleDiagnostics().run(list(modules)) if d.code == "SM041"]
    return [*static, *check_permission_collisions(list(modules))]


def test_same_view_prefix_is_a_warning_naming_both_modules():
    found = _sm041(_module("Contacts", view="/contacts"), _module("Deals", view="/contacts"))

    assert len(found) == 1
    assert found[0].level == DiagnosticLevel.WARNING
    assert "'Contacts' and 'Deals'" in found[0].message
    assert "view_prefix='/contacts'" in found[0].message
    assert "different view_prefix" in found[0].suggestion


def test_same_route_prefix_ignores_a_trailing_slash():
    found = _sm041(
        _module("Tickets", route="/api/tickets"), _module("Support", route="/api/tickets/")
    )

    assert [d.message.split(" both set ")[1].split(";")[0] for d in found] == [
        "route_prefix='/api/tickets'"
    ]


def test_same_admin_view_prefix_is_a_warning():
    [found] = _sm041(
        _module("Tickets", admin="/admin/tickets"), _module("Support", admin="/admin/tickets")
    )

    assert "admin_view_prefix='/admin/tickets'" in found.message
    # A module with an AdminSurface cannot set admin_view_prefix apart from it.
    assert "AdminSurface.prefix" in found.suggestion


def test_same_permission_key_in_two_modules_is_a_warning():
    found = _sm041(
        _module("Contacts", permissions=["contacts.view", "shared.export"]),
        _module("Deals", permissions=["deals.view", "shared.export"]),
    )

    assert len(found) == 1
    assert found[0].level == DiagnosticLevel.WARNING
    assert "'shared.export'" in found[0].message
    assert "'Contacts' and 'Deals'" in found[0].message


def test_distinct_and_empty_prefixes_and_keys_are_clean():
    assert not _sm041(
        _module("A", route="/api/a", view="/a", permissions=["a.view"]),
        _module("B", route="/api/b", view="/b", permissions=["b.view"]),
        _module("C"),
        _module("D"),
    )


def test_a_module_listing_its_own_key_twice_is_not_a_clash():
    assert not _sm041(_module("A", permissions=["a.view", "a.view"]))


def test_a_broken_permission_hook_is_skipped_not_raised():
    class Broken(ModuleBase):
        meta = ModuleMeta(name="Broken")

        def register_permissions(self, registry):
            raise RuntimeError("boom")

    assert not _sm041(Broken(), _module("Other", permissions=["other.view"]))


def test_registry_owner_tracking_feeds_the_dev_boot_check():
    registry = PermissionRegistry()
    registry.add("host.admin")  # no owner: the framework's own
    for owner, keys in (("Contacts", ["contacts.view", "shared.x"]), ("Deals", ["shared.x"])):
        registry.set_owner(owner)
        for key in keys:
            registry.add(key)
        registry.add_group(owner.lower(), ["shared.group_key"])
    registry.set_owner("")

    found = permission_key_collisions(registry.key_owners)

    assert sorted(
        "'shared.group_key'" in d.message or "'shared.x'" in d.message for d in found
    ) == [
        True,
        True,
    ]
    assert len(found) == 2
    assert all(d.level == DiagnosticLevel.WARNING for d in found)


def test_the_suggested_key_uses_the_snake_case_module_name():
    [found] = permission_key_collisions({"shared.x": ["Users", "ApiTokens"]})

    assert "'api_tokens.<action>'" in found.suggestion
