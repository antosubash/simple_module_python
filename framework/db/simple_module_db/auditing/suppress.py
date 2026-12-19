"""Ref-counted per-session audit suppression for seed and backfill writes."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session

_AUDIT_SUPPRESSED_KEY = "_sm_audit_suppressed"


def is_audit_suppressed(session: Session | AsyncSession) -> bool:
    """Return True while :func:`suppress_audit` is active on *session*."""
    return int(session.info.get(_AUDIT_SUPPRESSED_KEY, 0)) > 0


@contextmanager
def suppress_audit(session: Session | AsyncSession) -> Generator[None]:
    """Suppress ORM and non-strict DML audit capture on *session* at flush/execute time.

    Ref-counted via ``session.info`` so nested blocks stay suppressed until the
    outermost context exits. Because suppression is evaluated on the entire
    session during flush or statement execution, callers should flush prior work
    before entering and flush seeded ORM rows before exiting; bulk DML that
    would otherwise produce an audit record still raises
    :class:`UnauditedWriteError` when ``refuse_unaudited_dml`` is enabled
    (excluded-only updates remain permitted).
    """
    depth = int(session.info.get(_AUDIT_SUPPRESSED_KEY, 0))
    session.info[_AUDIT_SUPPRESSED_KEY] = depth + 1
    try:
        yield
    finally:
        remaining = int(session.info.get(_AUDIT_SUPPRESSED_KEY, 0)) - 1
        if remaining > 0:
            session.info[_AUDIT_SUPPRESSED_KEY] = remaining
        else:
            session.info.pop(_AUDIT_SUPPRESSED_KEY, None)
