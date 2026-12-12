---
name: simple-module-database
description: Use when adding SQLModel tables to a simple_module_python module, deciding whether to inherit a mixin, or debugging session/transaction behavior. Triggers on "add a table", "audit fields", "soft delete", "tenant scoping", "why is this commit firing twice", or any edit involving create_module_base, AuditMixin, SoftDeleteMixin, MultiTenantMixin, VersionedMixin, or get_db.
---

# simple_module_python: database

## Per-module Base

Every module that owns tables creates its own SQLAlchemy declarative `Base` from `simple_module_db.models.base.create_module_base(<name>)`. **Never share a Base across modules** and never use `sqlmodel.SQLModel.metadata` directly — autogenerate would then mix tables from unrelated modules.

```python
# orders/models.py
from sqlmodel import Field
from simple_module_db.models.base import create_module_base
from simple_module_db.models.mixins import AuditMixin

Base = create_module_base("orders")


class Order(Base, AuditMixin, table=True):
    __tablename__ = "orders_order"  # module-name prefix; required
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=200)
```

## Table naming

All modules — on Postgres and SQLite alike — share the host's single schema. Cross-module name collisions break things, so `__tablename__` must be prefixed with the module name (e.g. `orders_order`, `users_user`). The framework does not enforce the prefix; it's a convention the migrations and diagnostics rely on.

## Mixins

| Mixin | Adds | Behavior |
|---|---|---|
| `AuditMixin` | `created_at`, `updated_at`, `created_by`, `updated_by` | `created_at` defaults Python-side (and via `server_default`); `updated_at`/`created_by`/`updated_by` set by the `before_flush` listener from `current_user_id` + timestamp. |
| `SoftDeleteMixin` | `is_deleted`, `deleted_at`, `deleted_by` | `session.delete(obj)` → soft-delete; `SELECT` auto-filters deleted rows. |
| `MultiTenantMixin` | `tenant_id` | Auto-populated on insert from `current_tenant_id`. Column is **non-nullable**; with `multi_tenant` on, inserting with no bound tenant raises `MissingTenantError` even when `tenant_id` is set explicitly (cross-tenant writes go in `all_tenants()`); creating/mutating a row for a different tenant raises `TenantIsolationError`. `SELECT` auto-scoped when `current_tenant_id` is set. |
| `VersionedMixin` | `version: int` | Auto-incremented on update. Use for optimistic concurrency. |

List `Base` first; Python MRO handles mixin ordering after that:

```python
class Order(Base, AuditMixin, SoftDeleteMixin, MultiTenantMixin, table=True):
    __tablename__ = "orders_order"
    id: int | None = Field(default=None, primary_key=True)
```

### Bypassing the soft-delete filter

```python
stmt = select(Order).execution_options(include_deleted=True)
```

Don't query `WHERE is_deleted = false` manually — the listener already does it. Adding the filter twice doesn't break, but it signals you didn't know about the listener.

## Session lifecycle (`get_db`)

The per-request session opens once, and **the dependency commits or rolls back for you**:

| Outcome | What `get_db` does |
|---|---|
| Request succeeded **and** session has pending writes | `commit()` (one transaction) |
| Request succeeded **and** session is read-only | closes the transaction (rollback; loaded objects stay usable, no expiry) |
| Request raised | `rollback()` |

A pending-writes flag is set by flushes and session-executed INSERT/UPDATE/DELETE (follows savepoints: a rolled-back savepoint's writes no longer count) and by inspecting `session.new / dirty / deleted`. **Service code must not call `session.commit()`.** Manual commits double-commit on success and break the read-only optimization (which keeps read-only requests out of write-side profiling and pgBouncer transaction stats).

`session.flush()` is fine and sometimes necessary — use it when you need a DB-assigned primary key mid-request:

```python
async def create_order(session: AsyncSession, payload: OrderCreate) -> Order:
    order = Order(name=payload.name)
    session.add(order)
    await session.flush()  # order.id is now populated
    audit_log.record(order_id=order.id)
    return order  # the dependency commits when the request returns
```

For PostgreSQL, group standalone, non-locking SELECTs in `async with postgres_read(session)` from `simple_module_db` and consume the results inside the block. Do CPU work and external I/O after the block. Use `paginate(..., release_read=True)` for a buffered page. Keep caller-owned transactions, locks and streaming cursors under their owner's control. See `docs/database/sessions.md`.

## Pitfalls

- **Setting `tenant_id` manually.** `MultiTenantMixin` populates it on insert from request state (`current_tenant_id`). Setting it to a *different* tenant than the active context raises `TenantIsolationError`; changing it on an existing row raises too.
- **Legacy bulk APIs on tenant models.** `Session.bulk_save_objects()`, `bulk_insert_mappings()` and `bulk_update_mappings()` raise `TenantIsolationError` on a `MultiTenantMixin` model while a tenant is bound or strict mode is on; use `session.execute(insert(Model), rows)` / `session.execute(update(Model), rows)`, which are scoped. SQLite `INSERT OR REPLACE` into a tenant table and an INSERT embedded as a CTE are refused the same way.
- **`aliased(Model, <subquery>)` over Core.** A selectable built with `select(Other.__table__)` (or any Core read of a tenant-scoped / soft-deletable table other than the entity's own, or of the entity's own table with `GROUP BY`, `HAVING`, an aggregate or a window function) raises `TenantIsolationError`; build it from ORM entities (`select(Other)`), which the loader criteria scope. Relationships with `secondary=Link.__table__` are scoped in every loader (lazy, joined, selectin, subquery) only when `Link` is a mapped class using the mixins; a bare association `Table` is never filtered.
- **Objects made persistent in memory.** `make_transient_to_detached()` / `merge(load=False)` objects, and any detached object passed to `session.add()`, have their row's `tenant_id` read (once) before a flush writes them; another tenant's row raises `TenantIsolationError`. Load the row instead.
- **Querying `WHERE is_deleted = false` by hand.** The listener already does it. Use `execution_options(include_deleted=True)` only when you genuinely want deleted rows.

## Related skills

- **simple-module-migrations** — how the host turns these models into Alembic revisions
- **simple-module-conventions** — the SQLModel-everywhere rule that's the project-wide default
