# Models with SQLModel

SQLModel is the **project-wide standard for every model** — DB tables *and* DTOs. Do not use plain Pydantic `BaseModel`, and do not use SQLAlchemy's `DeclarativeBase` + `Mapped[...]` in module code.

One type system means one set of edge cases. You'll hit ty (type checker) false positives around SQLModel instrumentation — those are globally ignored in `pyproject.toml`. See the bottom of this page.

## Tables

```python
from simple_module_db.models.base import create_module_base
from simple_module_db.models.mixins import AuditMixin
from sqlmodel import Field

Base = create_module_base("orders")


class Order(Base, AuditMixin, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "orders_order"

    id: int | None = Field(default=None, primary_key=True)
    customer_email: str = Field(max_length=200, index=True)
    status: str = Field(default="pending", max_length=20)
```

`create_module_base("orders")` returns a dynamic base class, so table classes carry `# ty: ignore[unsupported-base]`.

### Table naming

All modules share the host's single schema, so `__tablename__` must be prefixed with the module name to avoid collisions: `orders_order`, `users_user`, etc. `create_module_base` does not enforce the prefix — it's a convention the framework relies on.

### Primary keys

Use `int | None = Field(default=None, primary_key=True)` for auto-increment. `None` is acceptable before insert; the session flush populates it.

For UUID keys (or foreign keys referencing `users_user.id`):

```python
import uuid
from fastapi_users_db_sqlalchemy.generics import GUID
from sqlmodel import Field

id: uuid.UUID = Field(default_factory=uuid.uuid4, sa_type=GUID, primary_key=True)
```

Use `sa_type=GUID` when matching `users_user.id` or other `GUID` columns: on SQLite, SQLModel's default `Uuid` stores bare 32-character hex while `GUID` stores dashed UUIDs, so a foreign key mixing the two never matches.

### Datetime columns

Bare `datetime` fields on SQLModel tables use SQLModel's `UTCDateTime`. Whenever a column needs an explicit `sa_type`, use `AwareDateTime()` from `simple_module_db.models.types` (never raw `sa.DateTime(timezone=True)`):

```python
from datetime import datetime
from simple_module_db.models.types import AwareDateTime
from sqlmodel import Field

expires_at: datetime | None = Field(default=None, sa_type=AwareDateTime())
```

`AwareDateTime` accepts naive UTC values on write and always reads back timezone-aware UTC datetimes on both SQLite and PostgreSQL.

### Foreign keys

```python
from sqlmodel import Field, Relationship


class OrderLine(Base, table=True):
    __tablename__ = "orders_order_line"

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders_order.id")
    quantity: int

    order: "Order" = Relationship(back_populates="lines")
```

For cross-module foreign keys, use the `contracts/` schema of the target module to know the expected column shape — migrations live centrally under `host/migrations/` (with `depends_on` ordering between module branches), so the target table's migration must come before the referencing module's migration. Cross-module FKs also complicate module uninstall; prefer application-level references where possible.

## DTOs (schemas)

DTOs are plain `SQLModel` subclasses — **not** `table=True`:

```python
# modules/orders/orders/contracts/schemas.py
from decimal import Decimal
from datetime import datetime
from pydantic import ConfigDict
from sqlmodel import Field, SQLModel


class OrderCreate(SQLModel):
    customer_email: str = Field(min_length=1, max_length=200)
    total: Decimal = Field(ge=0)


class OrderUpdate(SQLModel):
    status: str | None = Field(default=None, max_length=20)


class OrderOut(SQLModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_email: str
    total: Decimal
    status: str
    created_at: datetime
```

### Why not Pydantic `BaseModel`?

- You'd have two different field-definition syntaxes (`Field` meaning two different things depending on the import path).
- Validators don't transfer between `BaseModel` and SQLModel.
- One less place for someone to mistakenly mix them and hit cryptic errors.

### `model_config = ConfigDict(from_attributes=True)`

Required on output DTOs so you can do `OrderOut.model_validate(order)` where `order` is a SQLAlchemy-instrumented table instance. Without it you'd have to spread fields manually.

### Field validation

```python
class OrderCreate(SQLModel):
    customer_email: str = Field(min_length=1, max_length=200)
    total: Decimal = Field(ge=0, decimal_places=2)
```

Applied on input. If validation fails, FastAPI returns a 422 with the violations — no handler code needed.

## Contracts — the public surface

Everything a **consumer module** should import lives in `<module>/contracts/`:

```text
modules/orders/orders/contracts/
├── __init__.py        # re-exports
├── schemas.py         # SQLModel DTOs
├── events.py          # domain events
└── service.py         # Protocol (only if needed — see below)
```

Other modules import from `orders.contracts.schemas`, never from `orders.models` or `orders.service`. This boundary is social-not-enforced today (no diagnostic yet), but it's the first thing to check in a code review when coupling gets weird.

### Protocols

Only define a `Protocol` for a service when you have a **real** extension point — e.g. the storage backend where `LocalStorage`, `S3Storage`, and `InMemoryStorage` all need to be drop-in. For a single-implementation service, export the concrete class from `service.py` and have consumers type-hint against it directly. Don't ship dead `IFooService` boilerplate.

## Relationships

SQLModel `Relationship` is the usual pattern:

```python
class Order(Base, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "orders_order"

    id: int | None = Field(default=None, primary_key=True)
    lines: list["OrderLine"] = Relationship(back_populates="order")


class OrderLine(Base, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = "orders_order_line"

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders_order.id")
    order: Order = Relationship(back_populates="lines")
```

> [!WARNING]
> Do **not** add `from __future__ import annotations` to `models.py` when declaring SQLModel `Relationship` fields such as `list["OrderLine"]`: stringified annotations prevent SQLAlchemy from resolving forward references when configuring mappers.

For **async** loading, prefer explicit `selectinload` in queries over implicit lazy loading, which doesn't work with the async session:

```python
from sqlalchemy import select
from sqlalchemy.orm import selectinload

stmt = select(Order).options(selectinload(Order.lines))
result = await session.execute(stmt)
orders = result.scalars().all()
```

## Ty false positives

SQLModel declares fields with plain Python types (`str`, `int`) at class definition time, but SQLAlchemy instruments them with descriptors at runtime. Ty can't see through that, so the following rules are **globally ignored** in `pyproject.toml`:

- `unresolved-attribute`
- `unsupported-operator`
- `unknown-argument`
- `no-matching-overload`

Do not re-enable these rules in module-local configs. Real bugs caused by wrong field access surface in the test suite — these rules produce only noise.

In this repository `invalid-argument-type` and `invalid-assignment` stay **on** for shipped code (tests are exempt through `[[tool.ty.overrides]]`), because they catch real bugs. A query-building line that still trips them, such as `selectinload(User.roles)` or `model_config = ConfigDict(...)`, gets a line-level `# ty: ignore[<rule>]`. Apps scaffolded by `smpy new` ignore both rules globally, as before.

Write suppressions as `# ty: ignore[<rule>]`. A mypy-style `# type: ignore[<code>]` is matched against ty's rule names, so it silences nothing.

## Next steps

- [Per-module Base](/database/per-module-base) — how `create_module_base` and `build_module_metadata` work.
- [Mixins](/database/mixins) — `AuditMixin`, `SoftDeleteMixin`, `MultiTenantMixin`, `VersionedMixin`.
- [Session lifecycle](/database/sessions) — the `get_db` dependency and why you don't call `commit()`.
- [Migrations](/database/migrations) — Alembic autogenerate and branch labels (named revision targets).
