"""``ModuleTenancy.install_guard``: no ORM work on a module's tables unbound."""

from __future__ import annotations

import pytest
from simple_module_db import create_module_base, no_tenant, tenant_context
from simple_module_db.models.mixins import MultiTenantMixin
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy, TenantUnboundError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlmodel import Field

Base = create_module_base("guarded")
Other = create_module_base("unguarded")


class GuardedNote(Base, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "guarded_note"
    id: int | None = Field(default=None, primary_key=True)
    text: str = ""


class GuardedShared(Base, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "guarded_shared"
    id: int | None = Field(default=None, primary_key=True)


class UnguardedNote(Other, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "unguarded_note"
    id: int | None = Field(default=None, primary_key=True)


tenancy = ModuleTenancy("guarded")


@pytest.fixture
def session():
    class Guarded(Session):
        pass

    engine = create_engine("sqlite://", poolclass=StaticPool)
    for base in (Base, Other):
        base.metadata.create_all(engine)
    tenancy.install_guard(Guarded, Base)
    tenancy.install_guard(Guarded, Base)
    with no_tenant(), Guarded(engine) as session:
        yield session
    engine.dispose()


def _add(session: Session) -> GuardedNote:
    with tenant_context("acme"):
        note = GuardedNote(tenant_id="acme", text="a")
        session.add(note)
        session.commit()
        session.refresh(note)
    return note


def test_an_unbound_read_raises_and_a_bound_or_tagged_one_does_not(session):
    _add(session)
    stmt = select(GuardedNote)
    with pytest.raises(TenantUnboundError, match="GuardedNote queried"):
        session.execute(stmt)
    with tenant_context("acme"):
        assert len(session.execute(stmt).all()) == 1
    assert len(session.execute(tenancy.all_tenants(stmt)).all()) == 1


def test_an_unbound_write_change_or_delete_raises(session):
    session.add(GuardedNote(tenant_id="acme"))
    with pytest.raises(TenantUnboundError, match="GuardedNote written"):
        session.flush()
    session.rollback()
    note = _add(session)
    note.text = "b"
    with pytest.raises(TenantUnboundError):
        session.flush()
    session.rollback()
    with tenant_context("acme"):
        session.refresh(note)
    session.delete(note)
    with pytest.raises(TenantUnboundError):
        session.flush()


def test_only_the_modules_own_tenant_tables_are_guarded(session):
    session.add(GuardedShared())
    session.add(UnguardedNote(tenant_id="acme"))
    session.flush()
    session.execute(select(GuardedShared)).all()
    session.execute(select(UnguardedNote)).all()


def test_another_modules_tag_does_not_pass(session):
    with pytest.raises(TenantUnboundError):
        session.execute(ModuleTenancy("other").all_tenants(select(GuardedNote)))


def test_a_new_session_class_starts_unguarded():
    class Parent(Session):
        pass

    class Child(Parent):
        pass

    tenancy.install_guard(Parent, Base)
    assert tenancy.is_guarded(Parent)
    assert not tenancy.is_guarded(Child)
    assert not ModuleTenancy("other").is_guarded(Parent)
