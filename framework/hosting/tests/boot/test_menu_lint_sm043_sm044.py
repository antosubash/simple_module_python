"""SM043 (navbar entry hidden from anonymous visitors) and SM044 (unknown icon name)."""

import pytest
from simple_module_core.diagnostics import DiagnosticLevel
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection
from simple_module_hosting.boot._menu_lint import check_menu_entries, module_source_roots


def _check(*items: MenuItem, roots=()):
    registry = MenuRegistry()
    registry.add_many(list(items))
    return check_menu_entries(registry, roots)


def test_navbar_entry_with_default_requires_auth_is_warned():
    [found] = _check(MenuItem("Events", "/events", section=MenuSection.NAVBAR))

    assert found.code == "SM043"
    assert found.level == DiagnosticLevel.WARNING
    assert "'Events'" in found.message
    assert "requires_auth=False" in found.suggestion


def test_public_gated_and_non_navbar_entries_are_clean():
    assert not _check(
        MenuItem("Docs", "/docs", section=MenuSection.NAVBAR, requires_auth=False),
        MenuItem("Mine", "/mine", section=MenuSection.NAVBAR, permissions=["x.view"]),
        MenuItem("Staff", "/staff", section=MenuSection.NAVBAR, roles=["staff"]),
        MenuItem("Side", "/side", section=MenuSection.SIDEBAR),
    )


def test_unknown_icon_is_warned_with_a_close_name():
    [found] = _check(MenuItem("Shop", "/shop", icon="shopping-cat"))

    assert found.code == "SM044"
    assert "'shopping-cat'" in found.message
    assert "did you mean 'shopping-cart'?" in found.message


def test_valid_empty_and_namespaced_icons_are_clean():
    assert not _check(
        MenuItem("A", "/a", icon="users"),
        MenuItem("B", "/b", icon="shield-check"),
        MenuItem("C", "/c"),
        MenuItem("D", "/d", icon="my_module.orbit"),  # registerIcon convention
    )


def test_icon_registered_with_register_icon_in_app_sources_is_not_flagged(tmp_path):
    client = tmp_path / "client"
    client.mkdir()
    (client / "icons.ts").write_text("registry.registerIcon('ticket', TicketIcon);\n")

    assert not _check(MenuItem("Tickets", "/t", icon="ticket"), roots=[client])
    assert _check(MenuItem("Tickets", "/t", icon="ticket"), roots=[tmp_path / "missing"])


@pytest.mark.parametrize(
    "source",
    [
        ".venv/lib/python3.12/site-packages/tickets",  # an installed module
        "app/client_app",  # a flat host
        "app/host/client_app",
    ],
)
def test_register_icon_is_found_wherever_an_app_can_call_it(tmp_path, source):
    package = tmp_path / ".venv/lib/python3.12/site-packages/tickets"
    folder = tmp_path / source
    folder.mkdir(parents=True)
    (folder / "icons.ts").write_text('registerIcon("ticket", TicketIcon);\n')

    roots = [*module_source_roots([], tmp_path / "app"), package]

    assert not _check(MenuItem("Tickets", "/t", icon="ticket"), roots=roots)


def test_register_icon_in_node_modules_does_not_count(tmp_path):
    nested = tmp_path / "node_modules/pkg"
    nested.mkdir(parents=True)
    (nested / "icons.ts").write_text("registerIcon('ticket', TicketIcon);\n")

    assert _check(MenuItem("Tickets", "/t", icon="ticket"), roots=[tmp_path])


def test_one_finding_per_icon_lists_every_entry():
    [found] = _check(MenuItem("One", "/1", icon="ticket"), MenuItem("Two", "/2", icon="ticket"))

    assert "'One', 'Two'" in found.message
