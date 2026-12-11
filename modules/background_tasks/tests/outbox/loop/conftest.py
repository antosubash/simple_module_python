"""Shared fixtures for outbox loop tests."""

from __future__ import annotations

import threading
from collections.abc import Callable

import pytest


@pytest.fixture
def outbox_loop_threads() -> Callable[[], list[threading.Thread]]:
    return lambda: [t for t in threading.enumerate() if t.name == "outbox-loop" and t.is_alive()]
