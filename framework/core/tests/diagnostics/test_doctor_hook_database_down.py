"""SM036 does not blame a module for a database SM010/SM033 already reported."""

import socket

import pytest
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_core.diagnostics._doctor_hooks import database_unreachable, run_doctor_hooks

_SECRET = "postgresql://user:hunter2@db/app"


class _NeedsDatabase(ModuleBase):
    meta = ModuleMeta(name="Users")

    def doctor_diagnostics(self, database_url):
        raise ConnectionRefusedError(_SECRET)


SM033 = Diagnostic(DiagnosticLevel.WARNING, "SM033", "Could not reach the database.", "Data")
SM010 = Diagnostic(
    DiagnosticLevel.WARNING,
    "SM010",
    "Could not read the migration state (database or Alembic revisions); SM010 and SM011 "
    "were not checked",
    "migrations",
)


def test_hook_failure_after_sm033_is_a_warning_naming_the_class_not_the_text():
    [finding] = run_doctor_hooks([_NeedsDatabase()], _SECRET, [SM033])

    assert finding.code == "SM036"
    assert finding.level == DiagnosticLevel.WARNING
    assert "ConnectionRefusedError" in finding.message
    assert "database is unreachable" in finding.message
    assert "hunter2" not in str(finding)


def test_sm010_unreadable_state_counts_as_database_down():
    assert database_unreachable([SM010])
    [finding] = run_doctor_hooks([_NeedsDatabase()], _SECRET, [SM010])
    assert finding.level == DiagnosticLevel.WARNING


def test_hook_failure_with_a_reachable_database_stays_an_error_with_the_class():
    [finding] = run_doctor_hooks([_NeedsDatabase()], _SECRET, [])

    assert finding.level == DiagnosticLevel.ERROR
    assert "(ConnectionRefusedError)" in finding.message
    assert "hunter2" not in str(finding)


def test_other_sm033_findings_do_not_count_as_database_down():
    other = Diagnostic(DiagnosticLevel.ERROR, "SM033", "Token schema is outdated.", "Data")
    assert not database_unreachable([other])


def test_hook_bug_stays_an_error_even_when_the_database_is_down():
    class _Buggy(ModuleBase):
        meta = ModuleMeta(name="Buggy")

        def doctor_diagnostics(self, database_url):
            raise KeyError("missing")

    [finding] = run_doctor_hooks([_Buggy()], _SECRET, [SM033])

    assert finding.level == DiagnosticLevel.ERROR
    assert "(KeyError)" in finding.message


def test_a_driver_error_is_blamed_on_the_database_not_the_module():
    class InvalidCatalogNameError(Exception):  # asyncpg: the database does not exist
        pass

    class _NoDatabase(_NeedsDatabase):
        def doctor_diagnostics(self, database_url):
            raise InvalidCatalogNameError(_SECRET)

    [finding] = run_doctor_hooks([_NoDatabase()], _SECRET, [SM033])

    assert finding.level == DiagnosticLevel.WARNING


@pytest.mark.parametrize(
    ("error", "level"),
    [
        (OSError("Multiple exceptions: refused"), DiagnosticLevel.WARNING),
        (ConnectionResetError(), DiagnosticLevel.WARNING),
        (TimeoutError(), DiagnosticLevel.WARNING),
        (socket.gaierror(), DiagnosticLevel.WARNING),
        (FileNotFoundError(), DiagnosticLevel.ERROR),
        (PermissionError(), DiagnosticLevel.ERROR),
    ],
)
def test_only_connection_errors_are_blamed_on_the_database(error, level):
    class _Fails(_NeedsDatabase):
        def doctor_diagnostics(self, database_url):
            raise error

    [finding] = run_doctor_hooks([_Fails()], _SECRET, [SM033])

    assert finding.level == level
