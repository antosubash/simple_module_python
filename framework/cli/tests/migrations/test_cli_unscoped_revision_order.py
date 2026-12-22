"""An unscoped revision runs after every branch whose tables it may alter."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from simple_module_cli.migrations._revision_support import other_heads, pick_unscoped_head

_ENV = """
import sqlalchemy as sa
from alembic import context

engine = sa.create_engine(context.config.get_main_option("sqlalchemy.url"))
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
"""


def _write(versions: Path, revision: str, sql: str, *, down=None, needs=None, label=None) -> None:
    (versions / f"{revision}.py").write_text(
        "from alembic import op\n"
        f"revision = {revision!r}\ndown_revision = {down!r}\n"
        f"depends_on = {needs!r}\nbranch_labels = {label!r}\n"
        f"def upgrade():\n    op.execute({sql!r})\n"
    )


@pytest.fixture
def graph(tmp_path: Path):
    """``initial`` and ``orders`` branches, plus ``invoices``, which depends on ``orders``."""
    (tmp_path / "versions").mkdir()
    (tmp_path / "env.py").write_text(_ENV)
    _write(tmp_path / "versions", "init1", "create table i(a)", label=("initial",))
    _write(tmp_path / "versions", "orders1", "create table orders(a)", label=("orders",))
    _write(
        tmp_path / "versions", "inv1", "create table inv(a)", needs="orders1", label=("invoices",)
    )
    return tmp_path


def _config(root: Path, database: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(root))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{root / database}")
    return config


def _columns(root: Path, database: str) -> list[str]:
    with sqlite3.connect(root / database) as db:
        return [row[1] for row in db.execute("pragma table_info(orders)")]


def _script(root: Path) -> ScriptDirectory:
    return ScriptDirectory.from_config(_config(root, "unused.db"))


def _attach(root: Path, revision: str, column: str) -> None:
    script = _script(root)
    head = pick_unscoped_head(script)
    assert head
    down = script.get_revision(head).revision
    needs = tuple(other_heads(script, head)) or None
    sql = f"alter table orders add column {column}"
    _write(root / "versions", revision, sql, down=down, needs=needs)


def test_revision_applies_on_an_empty_and_on_a_current_database(graph) -> None:
    command.upgrade(_config(graph, "current.db"), "heads")
    _attach(graph, "fw1", "b")
    assert _script(graph).get_revision("fw1").down_revision == "init1"
    command.upgrade(_config(graph, "current.db"), "heads")
    _attach(graph, "fw2", "c")  # fw1 now implies every branch
    for database in ("current.db", "empty.db"):
        command.upgrade(_config(graph, database), "heads")
        assert _columns(graph, database) == ["a", "b", "c"]


def test_revision_moves_off_initial_when_another_branch_depends_on_it(graph) -> None:
    _write(graph / "versions", "orders1", "create table orders(a)", needs="init1")
    _write(graph / "versions", "notes1", "create table notes(a)", label=("notes",))
    _write(graph / "versions", "audit1", "create table audit(a)", label=("audit",))
    assert pick_unscoped_head(_script(graph)) == "inv1"  # through orders1, not the first by name
    _attach(graph, "fw1", "b")
    command.upgrade(_config(graph, "empty.db"), "heads")
    assert _columns(graph, "empty.db") == ["a", "b"]


def test_an_explicit_head_never_depends_on_its_own_dependents(graph) -> None:
    assert other_heads(_script(graph), "orders1") == ["init1"]
    assert other_heads(_script(graph), "base") == ["init1", "inv1"]
