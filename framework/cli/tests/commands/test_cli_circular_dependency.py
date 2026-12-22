"""A module cycle ends `smpy` with one line naming the edges, not a traceback."""

from __future__ import annotations

import pytest
from simple_module_cli import cli
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.modules.discovery import topological_sort


class _Tickets(ModuleBase):
    meta = ModuleMeta(name="Tickets", route_prefix="/api/tickets", view_prefix="/tickets")


class _Comments(ModuleBase):
    meta = ModuleMeta(
        name="Comments",
        route_prefix="/api/comments",
        view_prefix="/comments",
        depends_on=["Tickets"],
    )


class _TicketsBothWays(ModuleBase):
    meta = ModuleMeta(
        name="Tickets",
        route_prefix="/api/tickets",
        view_prefix="/tickets",
        optional_depends_on=["Comments"],
    )


def _raise_cycle():
    topological_sort([_Comments(), _TicketsBothWays()])


def test_main_reports_the_cycle_edges_and_kinds(monkeypatch, capsys):
    monkeypatch.setattr(cli, "app", _raise_cycle)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("ERROR: modules depend on each other in a circle: ")
    assert "Comments -> Tickets (depends_on)" in err
    assert "Tickets -> Comments (optional_depends_on)" in err
    assert "Traceback" not in err
    assert err.count("\n") == 1


def test_main_leaves_other_errors_alone(monkeypatch):
    def boom():
        raise RuntimeError("unrelated")

    monkeypatch.setattr(cli, "app", boom)
    with pytest.raises(RuntimeError, match="unrelated"):
        cli.main()


def test_exception_carries_edges_for_a_plain_cycle():
    with pytest.raises(Exception) as caught:
        topological_sort([_Comments(), _TicketsBothWays()])
    edges = set(caught.value.edges)
    assert edges == {
        ("Comments", "Tickets", "depends_on"),
        ("Tickets", "Comments", "optional_depends_on"),
    }
