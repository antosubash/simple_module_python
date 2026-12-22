# Your first module

A stage-by-stage walk-through: from `uv run smpy create-module` to a working Orders module with validated DTOs, a migration, a menu entry, typed API calls, and tests.

Assumes you have an app on disk created by `smpy new` (through [Quickstart](/guide/quickstart) step 4). If you already ran Quickstart steps 5–6 and scaffolded `modules/orders`, inspect the existing files below, skip re-running `smpy create-module`, and only run a follow-up migration if you change `models.py` (such as adding `SoftDeleteMixin`).

## 1. Scaffold

```bash
uv run smpy create-module orders --dest modules/orders
```

This creates `modules/orders/` with working CRUD against an `Order`
table (`name`, `description`, `is_active`). Inside an app workspace it also adds `simple_module_orders` to
`host/pyproject.toml` as a workspace source, runs `uv sync --all-packages` and
`npm install` from the app root, then `uv run smpy gen`. The printed next step
is a migration; applying it and restarting `make dev` finishes installation.
In a flat app, wire the standalone module with `uv run smpy add ./modules/orders`,
then run `make install`. See [project structure](/guide/project-structure).

New modules put shared settings and constants in `core/`, HTTP code in `web/`,
and reusable frontend code in `ui/`. Root lookup paths (`models.py`, `contracts/`,
`pages/`, `locales/`) stay fixed. Tests mirror `tests/<area>/<feature>/`, without
`__init__.py`, with module-prefixed basenames and root `conftest.py`; JS tests
stay in `tests-js/`. See [Module layout](/module-layout).

## 2. Define your domain model

Inspect or extend `modules/orders/orders/models.py`:

```python
from simple_module_db.models.base import create_module_base
from simple_module_db.models.mixins import AuditMixin, SoftDeleteMixin
from sqlmodel import Field

from orders.core.constants import (
    DESCRIPTION_MAX_LENGTH,
    NAME_MAX_LENGTH,
    TABLE_ORDER,
)

Base = create_module_base("orders")


class Order(Base, AuditMixin, SoftDeleteMixin, table=True):  # ty: ignore[unsupported-base]
    __tablename__ = TABLE_ORDER

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=NAME_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    is_active: bool = Field(default=True)
```

- Do **not** put `from __future__ import annotations` in `models.py` when declaring SQLModel `Relationship` fields with string forward references (`list["OrderLine"]`) — stringified annotations prevent SQLAlchemy from resolving the target class during mapper configuration.
- `# ty: ignore[unsupported-base]` silences ty's false positive on the dynamic `Base` returned by `create_module_base(...)`.
- `AuditMixin` adds `created_at`, `updated_at`, `created_by`, `updated_by` — populated automatically from the request user.
- `MultiTenantMixin` is added for you in a multi-tenant app (`smpy create-module --tenancy`, the default when `SM_MULTI_TENANT=true`), together with `require_tenant()` on the routers, tenant-role permissions and an isolation test. Without it every organisation shares the rows, and `smpy doctor` warns (`SM038`). See [Multi-tenancy](/framework/multi-tenancy#for-module-authors).
- `SoftDeleteMixin` (optional — not included in the initial `create-module` scaffold; add it alongside `AuditMixin` when you want soft deletes. If you already migrated in Quickstart, generate a follow-up migration and add `server_default=sa.false()` — or backfill existing rows before enforcing `NOT NULL` — on the non-nullable `is_deleted` column) turns the first `session.delete()` on a live row into `is_deleted=True` (deleting an already-trashed row permanently removes it, and `await hard_delete(session, instance)` purges a live row directly — see [`SoftDeleteMixin`](/database/mixins#softdeletemixin)). `SELECT` queries filter soft-deleted rows out by default; pass `execution_options(include_deleted=True)` to bypass.
- `__tablename__` must be prefixed with the module name (`TABLE_ORDER = "orders_order"` in `orders/core/constants.py`) so it doesn't collide with other modules' tables — every module shares the host's single schema on both Postgres and SQLite.

## 3. Update the DTOs

Inspect or extend `modules/orders/orders/contracts/schemas.py`:

```python
from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, field_validator
from sqlmodel import Field, SQLModel

from orders.core.constants import DESCRIPTION_MAX_LENGTH, NAME_MAX_LENGTH


class OrderOut(SQLModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    is_active: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None


class OrderCreate(SQLModel):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)


class OrderUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    is_active: bool | None = None

    @field_validator("name", "is_active", mode="before")
    @classmethod
    def _reject_explicit_null(cls, value: object) -> object:
        """Omitted means unchanged; an explicit null would hit a NOT NULL column."""
        if value is None:
            raise ValueError("must not be null")
        return value
```

DTOs are plain `SQLModel` subclasses — **not** `BaseModel` and **not** `table=True`. They're the public surface other modules import from `orders.contracts`. Note `# ty: ignore[invalid-assignment]` on `model_config` when checking with strict `invalid-assignment` enabled (the framework repo enables it; `smpy new` apps ignore it globally).

Length and range limits (`min_length`, `max_length`, `ge`, `le`) are enforced, but a format check is not. SQLModel's `Field` accepts `regex=` and silently **ignores** it, and it rejects pydantic's `pattern=` with a `TypeError`. Check formats with a `field_validator`, as `tenants.contracts.TenantCreate` does (the scaffold's `_reject_explicit_null` uses the same decorator). For example, to disallow leading/trailing whitespace on `name`:

```python
from pydantic import field_validator


class OrderCreate(SQLModel):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)

    @field_validator("name")
    @classmethod
    def _trim_check(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("name must not start or end with whitespace")
        return value
```

## 4. Generate a migration

```bash
uv run smpy migrations new orders -m "add orders tables"
```

Open `host/migrations/versions/XXXX_add_orders_tables.py` and eyeball it (the CLI resolves the host config and keeps the app root as its working directory):

- On an initial migration it creates the `orders_order` table; on a follow-up migration (for example after adding `SoftDeleteMixin` to a populated table) verify any new `NOT NULL` columns such as `is_deleted` carry `server_default=sa.false()` or an explicit backfill.
- The command creates a first root labelled `orders` (`down_revision = None`, automatically adding `--depends-on` for any existing branch labels named in `ModuleMeta.depends_on`), or selects `orders@head` for later revisions. It also scopes autogenerate to the target module's tables when that module owns tables (for CLI versions with `SM_MIGRATION_TARGET_MODULE` scoping). The label does not isolate rollbacks when revisions share ancestors or dependent branches: `alembic downgrade orders@base` unwinds `orders` along with any dependent revisions and shared ancestry beneath it. See [Removing one module's schema](/database/migrations#removing-one-modules-schema).

Apply:

```bash
make migrate
```

## 5. Wire up service + endpoints

The scaffold generates working CRUD in `modules/orders/orders/web/service.py`. Current templates use SQLAlchemy's `AsyncSession.execute(select(...))` (never `.exec()`), `exclude_unset=True` on updates, return `None` / `False` when a row is missing (never an uncaught `KeyError`), and call `await self.db.flush()` after deletes so soft-delete filters hide deleted rows immediately in the same session:

```python
# modules/orders/orders/web/service.py
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from orders.contracts.schemas import OrderCreate, OrderOut, OrderUpdate
from orders.models import Order


class OrderService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _get_entity(self, item_id: int) -> Order | None:
        # select(...).where(...) honours SoftDeleteMixin and MultiTenantMixin
        # even when an instance is already in the session's identity map.
        result = await self.db.execute(select(Order).where(Order.id == item_id))
        return result.scalar_one_or_none()

    async def get_all(self) -> list[OrderOut]:
        result = await self.db.execute(select(Order).order_by(col(Order.id)))
        return [OrderOut.model_validate(row) for row in result.scalars()]

    async def get_by_id(self, item_id: int) -> OrderOut | None:
        entity = await self._get_entity(item_id)
        if entity is None:
            return None
        return OrderOut.model_validate(entity)

    async def create(self, data: OrderCreate) -> OrderOut:
        entity = Order(**data.model_dump())
        self.db.add(entity)
        await self.db.flush()  # get the DB-assigned id
        await self.db.refresh(entity)
        return OrderOut.model_validate(entity)

    async def update(self, item_id: int, data: OrderUpdate) -> OrderOut | None:
        entity = await self._get_entity(item_id)
        if entity is None:
            return None
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(entity, field, value)
        await self.db.flush()
        await self.db.refresh(entity)
        return OrderOut.model_validate(entity)

    async def delete(self, item_id: int) -> bool:
        entity = await self._get_entity(item_id)
        if entity is None:
            return False
        await self.db.delete(entity)
        await self.db.flush()
        return True
```

Note the absence of `self.db.commit()`. The per-request `get_db` dependency commits if (and only if) there were pending writes. See [Session lifecycle](/database/sessions).

## 6. Register permissions and menu

`orders/core/constants.py` declares a `PermissionCatalogue` (`Permissions`) and menu constants; `orders/module.py` wires `permissions = Permissions`, `requires_framework`, `register_menu_items`, and `static_mounts`:

```python
# modules/orders/orders/core/constants.py
from simple_module_core.access.permissions import PermissionCatalogue


class Permissions(PermissionCatalogue, group="Orders"):
    VIEW = "orders.view"
    CREATE = "orders.create"
    EDIT = "orders.edit"
    DELETE = "orders.delete"


API_PREFIX = "/api/orders"
VIEW_PREFIX = "/orders"

MENU_LABEL = "Orders"
MENU_LABEL_KEY = "orders.nav.title"
MENU_URL = "/orders/"
MENU_ICON = "box"
MENU_ORDER = 50

TABLE_ORDER = "orders_order"

NAME_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 2000

NOT_FOUND_DETAIL = "Order not found"
```

```python
# modules/orders/orders/module.py
from __future__ import annotations

import importlib.resources
from pathlib import Path

from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from orders.core.constants import (
    API_PREFIX,
    MENU_ICON,
    MENU_LABEL,
    MENU_LABEL_KEY,
    MENU_ORDER,
    MENU_URL,
    VIEW_PREFIX,
    Permissions,
)


class OrdersModule(ModuleBase):
    permissions = Permissions

    meta = ModuleMeta(
        name="Orders",
        route_prefix=API_PREFIX,
        view_prefix=VIEW_PREFIX,
        depends_on=[],
        requires_framework=">=1.0,<2.0",
    )

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                key="orders.list",
                label=MENU_LABEL,
                label_key=MENU_LABEL_KEY,
                url=MENU_URL,
                icon=MENU_ICON,
                order=MENU_ORDER,
                section=MenuSection.SIDEBAR,
                group="content",
                permissions=[Permissions.VIEW],
            )
        )

    def static_mounts(self) -> dict[str, Path]:
        pkg_root = Path(str(importlib.resources.files("orders")))
        dist = pkg_root / "static" / "dist"
        if not dist.is_dir():
            return {}
        return {"/modules/orders/static": dist}
```

- `ModuleBase.permissions = Permissions` lets the default `register_permissions` hook register every member of the `PermissionCatalogue`.
- `MenuItem` sets `key="orders.list"`, `label=MENU_LABEL`, `label_key=MENU_LABEL_KEY` (translated server-side via `label_key`, falling back to `label`), trailing-slash `url="/orders/"` (avoiding a 307 redirect on navigation), lowercase canonical `group="content"`, and `permissions=[Permissions.VIEW]` (matching the view route's guard so unauthorized accounts never see a link that 403s).
- The default `register_routes` discovers the conventional API and view routers. `route_prefix` / `view_prefix` from `ModuleMeta` mount them at `/api/orders` and `/orders`; no route hook override is needed.

## 7. Enforce permissions on endpoints

The scaffold creates both `orders/web/endpoints/api.py` (REST JSON API under `/api/orders`, raising `HTTPException(status_code=404, ...)` when a service returns `None` or `False`) and `orders/web/endpoints/views.py` (Inertia pages and form actions under `/orders`, redirecting back to `/orders/` with HTTP 303 on missing edit targets and after form actions), using trailing slashes (`"/"`) on collection routes:

```python
# modules/orders/orders/web/endpoints/api.py (excerpt — keep the scaffold's PUT /{item_id} and DELETE /{item_id} handlers too)
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from simple_module_hosting.auth.permissions import RequiresPermission

from orders.contracts.schemas import OrderCreate, OrderOut, OrderUpdate
from orders.core.constants import NOT_FOUND_DETAIL, Permissions
from orders.web.deps import get_order_service
from orders.web.service import OrderService

router = APIRouter()


@router.get(
    "/",
    response_model=list[OrderOut],
    dependencies=[Depends(RequiresPermission(Permissions.VIEW))],
)
async def list_items(
    service: OrderService = Depends(get_order_service),
) -> list[OrderOut]:
    return await service.get_all()


@router.get(
    "/{item_id}",
    response_model=OrderOut,
    dependencies=[Depends(RequiresPermission(Permissions.VIEW))],
)
async def get_item(
    item_id: int,
    service: OrderService = Depends(get_order_service),
) -> OrderOut:
    result = await service.get_by_id(item_id)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return result


@router.post(
    "/",
    response_model=OrderOut,
    status_code=201,
    dependencies=[Depends(RequiresPermission(Permissions.CREATE))],
)
async def create_item(
    data: OrderCreate,
    service: OrderService = Depends(get_order_service),
) -> OrderOut:
    return await service.create(data)
```

In `orders/web/endpoints/views.py`, Inertia form POST routes declare `Depends(api_equivalent(...))` from `simple_module_hosting.auth.api_equivalent` alongside `RequiresPermission(...)` as a parity-test contract declaring which token-capable `/api/orders/...` operation performs the equivalent action (you still implement the JSON API route separately):

```python
# modules/orders/orders/web/endpoints/views.py (excerpt)
from fastapi import APIRouter, Depends
from simple_module_hosting.auth.api_equivalent import api_equivalent
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from starlette.responses import RedirectResponse

from orders.contracts.schemas import OrderCreate
from orders.core.constants import API_PREFIX, MENU_URL, Permissions
from orders.web.deps import get_order_service
from orders.web.service import OrderService

router = APIRouter()


@router.get(
    "/",
    response_model=None,
    dependencies=[Depends(RequiresPermission(Permissions.VIEW))],
)
async def browse(
    inertia: InertiaDep,
    service: OrderService = Depends(get_order_service),
) -> InertiaResponse:
    items = await service.get_all()
    return await inertia.render(
        "Orders/Browse",
        {"items": [item.model_dump(mode="json") for item in items]},
    )


@router.post(
    "/",
    response_model=None,
    dependencies=[
        Depends(RequiresPermission(Permissions.CREATE)),
        Depends(api_equivalent("POST", API_PREFIX + "/")),
    ],
)
async def create_submit(
    data: OrderCreate,
    service: OrderService = Depends(get_order_service),
) -> RedirectResponse:
    await service.create(data)
    return RedirectResponse(MENU_URL, status_code=303)
```

`RequiresPermission` returns 401 if the request is unauthenticated and 403 if the resolved permissions (`request.state.resolved_permissions`, populated from the user's roles) don't include the required permission. A wildcard grant short-circuits the check.

Whenever you change your `/api/orders` request or response shapes, regenerate the typed client in `orders/pages/api.generated.ts`:

```bash
uv run smpy openapi gen-types --module orders
```

## 8. Build the React page

`pages/Browse.tsx` was scaffolded — it imports typed `keys` from `./i18n.generated`, the typed client and DTO types (`api`, `components`) from `./api.generated`, wraps itself in `PageShell` with `<Head />`, and sets `Browse.layout = [AuthenticatedLayout]`:

```tsx
import { Head, Link, router } from '@inertiajs/react';
import { useT } from '@simple-module-py/i18n';
import { Inbox, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { keys } from './i18n.generated';
import { ConfirmActionDialog } from '@simple-module-py/ui/components/ConfirmActionDialog';
import { EmptyState } from '@simple-module-py/ui/components/EmptyState';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { useApiErrorToast } from '@simple-module-py/ui/hooks/use-api-error-toast';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { apiResult } from '@simple-module-py/ui/lib/api';
import { api, type components } from './api.generated';

/** The API's DTO, generated from `OrderOut` — the view sends the same shape. */
type Item = components['schemas']['OrderOut'];

export default function Browse({ items }: { items: Item[] }) {
  const { t } = useT();
  const showError = useApiErrorToast(keys.orders.browse.delete_failed);
  const [deleting, setDeleting] = useState<Item | null>(null);
  const editLabel = t(keys.orders.browse.edit_link);

  async function remove(item: Item) {
    const result = await apiResult(
      api.DELETE('/api/orders/{item_id}', { params: { path: { item_id: item.id } } }),
    );
    showError(result);
    if (result.ok) router.reload({ only: ['items'] });
  }

  return (
    <PageShell
      title={t(keys.orders.browse.title)}
      description={t(keys.orders.browse.description)}
    >
      <Head title={t(keys.orders.browse.title)} />
      <div className="mb-4 flex justify-end">
        <Button asChild>
          <Link href="/orders/create">{t(keys.orders.browse.new_button)}</Link>
        </Button>
      </div>
      {items.length === 0 ? (
        <EmptyState
          icon={Inbox}
          title={t(keys.orders.browse.empty_title)}
          description={t(keys.orders.browse.empty_description)}
        />
      ) : (
        <ul className="divide-y">
          {items.map((item) => (
            <li key={item.id} className="flex items-center justify-between gap-4 py-2">
              <span className="min-w-0 break-words">{item.name}</span>
              <span className="flex shrink-0 gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link href={`/orders/${item.id}/edit`}>{editLabel}</Link>
                </Button>
                <Button variant="outline" size="sm" onClick={() => setDeleting(item)}>
                  {t(keys.orders.browse.delete_button)}
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <ConfirmActionDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        icon={Trash2}
        title={t(keys.orders.browse.delete_title, { name: deleting?.name ?? '' })}
        description={t(keys.orders.browse.delete_description)}
        confirmLabel={t(keys.orders.browse.delete_button)}
        cancelLabel={t(keys.orders.browse.cancel_button)}
        onConfirm={() => deleting && remove(deleting)}
      />
    </PageShell>
  );
}

Browse.layout = [AuthenticatedLayout];
```

Translations (`orders/locales/en.json`). `keys.orders.*` in `orders/pages/i18n.generated.ts` is generated from this file by `uv run smpy gen` (which `make install`, `make build`, and `uv run smpy dev` run automatically), so a new key needs a `gen` pass before `tsc` sees it:

```json
{
  "nav": {
    "title": "Orders"
  },
  "browse": {
    "title": "Orders",
    "description": "Manage your orders",
    "new_button": "New Order",
    "empty_title": "No orders yet",
    "empty_description": "Get started by creating your first order.",
    "edit_link": "Edit",
    "delete_button": "Delete",
    "delete_title": "Delete {name}?",
    "delete_description": "This cannot be undone.",
    "cancel_button": "Cancel",
    "delete_failed": "Could not delete the order."
  },
  "form": {
    "name_label": "Name",
    "description_label": "Description"
  },
  "create": {
    "title": "New Order",
    "submit_button": "Create"
  },
  "edit": {
    "title": "Edit Order",
    "submit_button": "Save"
  }
}
```

Keys flatten at boot: `orders.nav.title`, `orders.browse.title`, etc. See [Internationalization](/framework/i18n).

## 9. Write a test

Async tests run under `asyncio_mode = "auto"`, so no `@pytest.mark.asyncio` decorator is needed. Use trailing slashes on collection routes (`/api/orders/` and `/orders/`):

```python
# modules/orders/tests/web/crud/test_orders_crud.py
from simple_module_test import inertia_page


async def test_create_and_list_orders(authenticated_client):
    r = await authenticated_client.post(
        "/api/orders/",
        json={"name": "Widget order"},
    )
    assert r.status_code == 201
    created = r.json()
    assert created["name"] == "Widget order"

    r = await authenticated_client.get("/api/orders/")
    assert r.status_code == 200
    assert any(o["id"] == created["id"] for o in r.json())


async def test_browse_page_renders(authenticated_client):
    r = await authenticated_client.get("/orders/")
    assert r.status_code == 200
    inertia_page(r).assert_component("Orders/Browse")
```

The `authenticated_client` fixture from the `simple_module_test` plugin seeds an admin user and carries a signed session cookie. The `db_session` fixture creates all module tables and stamps the Alembic head so the boot-time migration check passes. See [Fixtures](/testing/fixtures).

Run:

```bash
uv run pytest modules/orders/tests/ -v
```

## 10. Verify end-to-end

Restart `make dev` and visit `http://localhost:8000/orders/`. Development boot and `make doctor` run the `SM0xx` diagnostics suite (`ERROR`-level diagnostics stop dev boot and `make doctor`, while warnings print to stderr). Production skips the full static suite and enforces strict module discovery, auth-provider selection (`SM020`), migrations (`SM010`), SPA prefix overlap (`SM032`), and data compatibility errors (`SM033`). If you see an `SM003` or `SM004` warning, the Inertia key in `views.py` doesn't match the file you created in `pages/` — see [Pages & discovery](/frontend/pages) and the full list of [diagnostic codes](/reference/diagnostic-codes).

## Next steps

You've shipped a module. Pick the rabbit hole that matches what you need next:

- [Database / Models](/database/models) — the SQLModel conventions and mixins you'll use for every table.
- [Framework / Permissions](/framework/permissions) — how `RequiresPermission` resolves roles and direct grants.
- [Framework / Events](/framework/events) — publishing `OrderPlaced` and subscribing from another module.
- [Framework / Settings](/framework/settings) and the [`settings` module](/modules/settings) — DB-backed config with hot reload.
- [Module authoring](/module-authoring) — when you're ready to package the module for distribution.
