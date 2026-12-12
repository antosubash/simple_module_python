"""Both worker engines must return their checkout even when the job fails."""

from contextlib import nullcontext

import pytest
from background_tasks.core import sync_db
from background_tasks.outbox import worker
from sqlalchemy import text


@pytest.mark.postgres
@pytest.mark.parametrize("fail", [False, True])
def test_worker_returns_postgres_checkouts(settings, fail):
    def outcome():
        return pytest.raises(RuntimeError, match="job failed") if fail else nullcontext()

    async def job(factory):
        async with factory() as db:
            assert await db.scalar(text("select 1")) == 1
            if fail:
                raise RuntimeError("job failed")

    sync_db.set_database_url(settings.database_url)
    try:
        with outcome(), sync_db.sync_session() as db:
            assert db.scalar(text("select 1")) == 1
            if fail:
                raise RuntimeError("job failed")
        assert db.get_bind().pool.checkedout() == 0
        with outcome():
            worker.run_with_worker_session(job)
        assert worker.worker_session_factory().kw["bind"].pool.checkedout() == 0
    finally:
        worker.reset_worker_state()
        sync_db.set_database_url(None)
