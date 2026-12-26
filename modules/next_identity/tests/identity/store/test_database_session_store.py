"""The SDK's store contract over the app's database."""

import time

from next_identity.identity.store import DatabaseSessionStore
from next_identity.models import NextIdentitySession
from simple_module_db import independent_session
from sqlalchemy import select, update


async def _rows(app):
    async with independent_session(app) as db:
        return (await db.execute(select(NextIdentitySession))).scalars().all()


async def _expire_everything(app):
    async with independent_session(app) as db:
        await db.execute(update(NextIdentitySession).values(expires_at=int(time.time()) - 1))


async def test_set_replaces_and_delete_forgets(identity_app):
    store = DatabaseSessionStore(identity_app)
    await store.set("k", "one", 60)
    await store.set("k", "two", 60)
    assert await store.get("k") == "two"
    assert await store.get("other") is None
    await store.delete("k")
    assert await store.get("k") is None


async def test_expired_entries_are_ignored_and_purged(identity_app):
    await DatabaseSessionStore(identity_app).set("old", "v", 60)
    await _expire_everything(identity_app)
    store = DatabaseSessionStore(identity_app)
    assert await store.get("old") is None
    await store.set("new", "v", 60)
    assert len(await _rows(identity_app)) == 1


async def test_keys_and_tokens_are_not_readable_in_the_table(identity_app, sign_in, whoami):
    await sign_in()
    assert await whoami()
    (row,) = await _rows(identity_app)
    assert len(row.key) == 64
    assert not any(secret in row.value for secret in ("access-1", "refresh-1", "alice"))
