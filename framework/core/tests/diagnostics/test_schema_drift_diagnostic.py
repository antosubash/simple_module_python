"""SM039 formatting, SM011's runnable suggestion, and no leaked error text."""

from pathlib import Path

from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.diagnostics import DiagnosticLevel, MigrationDiagnostics
from simple_module_core.diagnostics import _schema_drift as sd
from simple_module_core.diagnostics._types import first_few
from simple_module_db.schema.drift import SchemaDifference


class _Datasets(ModuleBase):
    meta = ModuleMeta(name="Datasets")


def test_sm011_suggests_smpy_migrations_new_with_the_module_label():
    [found] = MigrationDiagnostics().check_table_coverage(
        {"datasets_dataset"}, set(), {"datasets_dataset": "datasets"}
    )

    assert found.code == "SM011"
    assert 'smpy migrations new datasets -m "add datasets_dataset"' in found.suggestion
    assert "make migration" not in found.suggestion


def test_sm011_without_an_owner_says_module_placeholder_not_a_broken_make_target():
    [found] = MigrationDiagnostics().check_table_coverage({"orphan"}, set())

    assert "smpy migrations new <module>" in found.suggestion
    assert "make migration" not in found.suggestion


def test_drift_for_a_table_sm011_already_reported_is_not_repeated(monkeypatch):
    monkeypatch.setattr(
        "simple_module_db.schema.drift.schema_drift",
        lambda url, ini: [
            SchemaDifference("add_table", "datasets_dataset"),
            SchemaDifference("add_index", "datasets_dataset", "ix_datasets_dataset_name"),
            SchemaDifference("add_column", "datasets_row", "x"),
        ],
    )

    found = sd.schema_drift_diagnostics(
        [_Datasets()], "sqlite:///x", Path("a.ini"), reported_missing_tables={"datasets_dataset"}
    )

    assert len(found) == 1
    assert "datasets_dataset" not in found[0].message
    assert 'smpy migrations new datasets -m "' in found[0].suggestion


def test_a_failed_comparison_is_a_warning_naming_only_the_exception_class(monkeypatch):
    def boom(url, ini):
        raise ConnectionRefusedError("postgresql://user:hunter2@db/app")

    monkeypatch.setattr("simple_module_db.schema.drift.schema_drift", boom)

    [found] = sd.schema_drift_diagnostics([_Datasets()], "x", Path("a.ini"))

    assert found.level == DiagnosticLevel.WARNING
    assert "ConnectionRefusedError" in found.message
    assert "hunter2" not in str(found)


class _User(ModuleBase):
    meta = ModuleMeta(name="User")


def test_a_table_is_not_given_to_a_module_whose_name_is_only_a_partial_word(monkeypatch):
    monkeypatch.setattr(
        "simple_module_db.schema.drift.schema_drift",
        lambda url, ini: [SchemaDifference("remove_table", "users_old")],
    )

    [found] = sd.schema_drift_diagnostics([_User()], "sqlite:///x", Path("a.ini"))

    assert found.module_name == "migrations"
    assert "smpy migrations new <module>" in found.suggestion


def test_first_few_counts_only_what_it_leaves_out():
    assert first_few(["a", "b", "c"]) == "a, b, c"
    assert first_few(["a", "b", "c", "d"]) == "a, b, c and 1 more"
