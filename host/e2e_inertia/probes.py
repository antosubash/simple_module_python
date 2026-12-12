"""Development-only loader counters shared by the test server's workers."""

import os
import sqlite3
from collections.abc import Callable
from functools import cache
from typing import Any


@cache
def _probes() -> sqlite3.Connection:
    # CI routes the reset, loader and read to different workers in the same run.
    db = sqlite3.connect(os.getenv("E2E_PROBES_DB", ":memory:"), autocommit=True)
    db.execute("CREATE TABLE IF NOT EXISTS probes (name TEXT PRIMARY KEY, calls INTEGER NOT NULL)")
    return db


def snapshot() -> dict[str, int]:
    return dict(_probes().execute("SELECT name, calls FROM probes"))


def reset() -> None:
    _probes().execute("DELETE FROM probes")


def count(name: str) -> int:
    return (
        _probes()
        .execute(
            "INSERT INTO probes VALUES (?, 1) ON CONFLICT(name) DO UPDATE "
            "SET calls = calls + 1 RETURNING calls",
            (name,),
        )
        .fetchone()[0]
    )


def loader(name: str, value: Any = None) -> Callable[[], Any]:
    def load():
        call = count(name)
        return call if value is None else value

    return load
