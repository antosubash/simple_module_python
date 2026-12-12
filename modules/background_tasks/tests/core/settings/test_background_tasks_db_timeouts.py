"""Worker pool and startup timeouts (#531)."""

from types import SimpleNamespace

import pytest
from background_tasks.core import sync_db
from background_tasks.core.db_settings import worker_database_options
from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.outbox import worker as outbox_worker
from pydantic import ValidationError
from simple_module_test.db.database import database_url_for_tests
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError


def options(**changes):
    host = SimpleNamespace(
        db_pool_timeout=17,
        db_connect_timeout=4,
        db_statement_timeout_ms=1000,
        db_idle_in_tx_timeout_ms=2000,
        db_idle_session_timeout_ms=3000,
    )
    return worker_database_options(host, BackgroundTasksSettings(**changes))


@pytest.fixture(autouse=True)
def cleanup():
    yield
    outbox_worker.reset_worker_state()
    sync_db.dispose_sync_engine()


def test_worker_env(monkeypatch):
    monkeypatch.setenv("SM_BG_TASKS_DB_POOL_SIZE", "4")
    monkeypatch.setenv("SM_BG_TASKS_DB_MAX_OVERFLOW", "5")
    monkeypatch.setenv("SM_BG_TASKS_DB_RECYCLE", "90")
    monkeypatch.setenv("SM_BG_TASKS_DB_STATEMENT_TIMEOUT_MS", "0")
    result = options()
    assert result == {
        "pool_size": 4,
        "max_overflow": 5,
        "pool_recycle": 90,
        "pool_timeout": 17,
        "connect_timeout": 4,
        "statement_timeout_ms": 0,
        "idle_in_tx_timeout_ms": 2000,
        "idle_session_timeout_ms": 3000,
    }


def test_worker_env_rejects_unlimited_pool_size(monkeypatch):
    monkeypatch.setenv("SM_BG_TASKS_DB_POOL_SIZE", "0")
    with pytest.raises(ValidationError) as exc:
        options()
    assert any(
        error["loc"] == ("db_pool_size",) and error["type"] == "greater_than_equal"
        for error in exc.value.errors()
    )


def test_sync_options():
    sync_db.set_database_url("postgresql+asyncpg://localhost/db")
    sync_db.configure_database(options())
    engine = sync_db.get_sync_session_factory().kw["bind"]
    assert engine.pool.timeout() == 17
    assert engine.pool.size() == 2
    captured = {}

    @event.listens_for(engine, "do_connect")
    def capture(dialect, record, args, kwargs):
        captured.update(kwargs)
        raise RuntimeError("captured")

    with pytest.raises(RuntimeError, match="captured"):
        engine.connect()
    assert captured["connect_timeout"] == 4
    assert captured["options"] == (
        "-c statement_timeout=1000 -c idle_in_transaction_session_timeout=2000"
        " -c idle_session_timeout=3000"
    )


@pytest.mark.parametrize(
    ("overrides", "pool"),
    [
        ({}, {"pool_size": 1, "max_overflow": 2}),
        # SM_BG_TASKS_DB_POOL_SIZE=1 / _MAX_OVERFLOW=0 must bound the outbox engine
        # too, so a per-role CONNECTION LIMIT can budget the web process (#1367).
        ({"db_pool_size": 1, "db_max_overflow": 0}, {"pool_size": 1, "max_overflow": 0}),
        ({"db_pool_size": 4, "db_max_overflow": 1}, {"pool_size": 1, "max_overflow": 1}),
    ],
)
async def test_outbox_options(monkeypatch, settings, overrides, pool):
    sync_db.set_database_url("postgresql+asyncpg://localhost/db")
    sync_db.configure_database(options(**overrides))
    outbox_worker.configure_principals(settings)
    captured = {}
    cache = {}
    monkeypatch.setattr(outbox_worker, "worker_loop_cache", lambda: cache)
    original = outbox_worker.init_db

    def capture(url, **kwargs):
        captured.update(kwargs)
        return original(url, **kwargs)

    monkeypatch.setattr(outbox_worker, "init_db", capture)
    factory = outbox_worker.worker_session_factory()
    assert captured == options(**overrides) | pool
    engine = factory.kw["bind"]
    assert engine.pool.size() == pool["pool_size"]
    assert engine.pool._max_overflow == pool["max_overflow"]
    await outbox_worker._dispose_cached(cache)


def test_sync_engine_honours_worker_pool_settings():
    sync_db.set_database_url("postgresql+asyncpg://localhost/db")
    sync_db.configure_database(options(db_pool_size=1, db_max_overflow=0))
    engine = sync_db.get_sync_session_factory().kw["bind"]
    assert engine.pool.size() == 1
    assert engine.pool._max_overflow == 0


@pytest.mark.postgres
def test_worker_statement_timeout():
    sync_db.set_database_url(database_url_for_tests())
    sync_db.configure_database(options())
    with (
        sync_db.get_sync_session_factory()() as session,
        pytest.raises(DBAPIError, match="statement timeout"),
    ):
        session.execute(text("SELECT pg_sleep(2)"))
