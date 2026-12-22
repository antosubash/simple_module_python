"""The listeners behind ``ModuleTenancy.install_guard``."""

from __future__ import annotations

from typing import Any

from simple_module_db import current_tenant_id
from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session


class TenantUnboundError(RuntimeError):
    """A module's statement ran with no tenant bound. Always a bug, never a user
    error: the entry point that reached it forgot to bind one."""


def is_guarded(session_class: Any, package: str) -> bool:
    """Read off the class itself, not ``event.contains``.

    SQLAlchemy keys its event registry on ``id(target)``, so a fresh session
    class that reuses a collected one's id reads as already guarded. A flag in
    the class's own ``__dict__`` dies with the class and is never inherited.
    """
    return bool(vars(session_class).get(_flag(package), False))


def _flag(package: str) -> str:
    return f"_sm_{package}_tenant_guard"


def install(session_class: Any, base: type, *, package: str, option: str) -> None:
    """Register both listeners for ``base``'s tenant-owned models, once per session class."""
    if is_guarded(session_class, package):
        return
    owned_cache: dict[type, bool] = {}

    def owned(cls: type) -> bool:
        # Cached: asked for every mapper of every statement.
        found = owned_cache.get(cls)
        if found is None:
            found = owned_cache[cls] = issubclass(cls, MultiTenantMixin) and issubclass(cls, base)
        return found

    def on_execute(state: ORMExecuteState) -> None:
        if current_tenant_id.get() is not None or state.execution_options.get(option, False):
            return
        for mapper in state.all_mappers:
            if owned(mapper.class_):
                raise TenantUnboundError(
                    f"{mapper.class_.__name__} queried with no tenant bound; bind one with "
                    f"{package}'s ModuleTenancy.scope(), or tag a deliberate cross-tenant "
                    "read with its all_tenants()"
                )

    def on_flush(session: Session, _context: Any, _instances: Any) -> None:
        if current_tenant_id.get() is not None:
            return
        touched = [obj for obj in session.dirty if session.is_modified(obj)]
        for obj in (*session.new, *touched, *session.deleted):
            if owned(type(obj)):
                raise TenantUnboundError(
                    f"{type(obj).__name__} written with no tenant bound; bind one with "
                    f"{package}'s ModuleTenancy.scope()"
                )

    event.listen(session_class, "do_orm_execute", on_execute)
    event.listen(session_class, "before_flush", on_flush)
    setattr(session_class, _flag(package), True)
