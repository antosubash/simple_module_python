# Shared props & layout

Every Inertia response carries a set of shared props attached by `InertiaLayoutDataMiddleware`. They're available on every page without the server-side handler having to pass them.

## The contract

```ts
// The exported SharedProps type (packages/ui/src/types.ts) covers auth + menus + i18n, plus
// the optional csrfToken, signup, homeUrl, demo and branding props:
interface SharedProps {
  auth: {
    user: { name: string; email: string; roles: string[] } | null;
    isAuthenticated: boolean;
    permissions: string[];
  };
  menus: {
    sidebar: MenuItem[];
    adminSidebar: MenuItem[];
    navbar: MenuItem[];
    userDropdown: MenuItem[];
  };
  // Groups with at least one visible entry, in display order (see /framework/menus).
  menuGroups?: Partial<Record<keyof SharedProps['menus'], MenuGroupInfo[]>>;
  csrfToken?: string;
  signup?: { allowed: boolean };
  homeUrl?: string;
  demo?: { active: boolean; readOnly: boolean };
  branding?: BrandingShared;
  i18n?: I18nSharedProps;
}

// Full Inertia page responses carry an `i18n` block (read via usePage().props.i18n);
// partial reloads using `only` / `except` can omit excluded shared props while the client retains them:
interface I18nSharedProps {   // SharedProps['i18n']
  locale: string;
  audience?: 'public' | 'full';
  supportedLocales: string[];
  messages: Record<string, string> | null;   // null when the tab reports the same locale and audience
}
```

Modules add their own props. The `tenants` module sends `tenant`, and `orgSwitcher`
while `multi_tenant` is on (see [tenants](/modules/tenants)).

## How they're populated

`InertiaLayoutDataMiddleware` resolves permissions eagerly and installs a memoised
async layout factory. Page dependencies and error rendering resolve that factory;
JSON API requests and downloads skip it. The resolved props remain available as
`request.state.inertia_shared`; custom readers first await
`resolve_inertia_shared(request)` from `simple_module_hosting.frontend.inertia_deps`.
For each rendered page, it reads:

- `request.state.user` (set by the auth middleware) and the registered `app.state.principal_serializer` to build `auth.user`. The user's roles drive `auth.permissions`.
- `menu_registry.get_for_request(...)`, filtered by the user's auth state, roles and permissions, then ordered, grouped and nested, to build `menus`; `menu_registry.visible_groups(...)` builds `menuGroups`. See [Menus](/framework/menus).
- `request.state.locale` + `app.state.sm.i18n_registry` to build `i18n`.

Then it stores the result on `request.state.inertia_shared`, which `get_inertia` (`simple_module_hosting.frontend.inertia_deps`) shares into the Inertia payload.

When no provider supplies `branding`, hosting adds a branding block with `appName`
set to the resolved name and the remaining fields set to `null`, using the host
API title as the name fallback. This keeps layouts and browser title
suffixes named without the branding module. Set the code default with
`build_host_app(..., app_name="Acme")` or `create_app(..., app_name="Acme")`;
see [host settings](/framework/settings) for override precedence.

## Accessing from a page

`@simple-module-py/ui` registers `SharedProps` with Inertia (`InertiaConfig.sharedPageProps`), so `usePage().props` is already typed: no generic, no cast. A page gets its own props as typed component arguments; a component or layout that needs the page's own props as well uses `usePageProps<T>()`, which returns `T & SharedProps & { errors }`. Use `useT` from `@simple-module-py/i18n` for translations:

```tsx
import { useT } from "@simple-module-py/i18n";
import { usePageProps } from "@simple-module-py/ui";

interface Props {
  orders: Order[];
}

// A page: own props as arguments, shared ones from usePageProps.
export default function Browse({ orders }: Props) {
  const { auth, menus } = usePageProps();
  const { t } = useT();
  // auth.user, auth.permissions, menus.sidebar, ...
}

// A component that cannot receive props as arguments:
function OrderCount() {
  const { orders } = usePageProps<Props>();
  return <span>{orders.length}</span>;
}
```

Do not write `usePage<{ props: X }>().props as unknown as X`. The `usePage` generic is the props type itself, not `{ props: X }`, so that form was already wrong, and the cast hid it. `make lint` (`scripts/check_no_double_cast.py`) rejects `as unknown as` in pages, components, `packages/ui` and `host/client_app` unless the line (or the one above) carries `// cast-ok: <reason>`.

The layouts in `@simple-module-py/ui` (`SidebarLayout`, `PublicLayout`, …) read these props for you, so most pages don't touch `usePage` directly.

## `auth.user` — the principal serializer

The framework doesn't know the shape of your `User`. A module (the `auth` module) assigns a serializer to `app.state.principal_serializer` during `register_settings`:

```python
# modules/auth/auth/module.py
def _serialize_principal(user: UserContext) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "roles": user.roles,
    }


class AuthModule(ModuleBase):
    def register_settings(self, app: FastAPI) -> None:
        app.state.auth = AuthState()
        app.state.principal_serializer = _serialize_principal
```

Without a registered serializer, `auth.user` is `None` even when a user is authenticated. This is intentional — the framework has no opinion on what a "user" is. If you replace the auth module with your own, register your own serializer on `app.state.principal_serializer`.

## Menus

Populated from the `MenuRegistry`. Each module adds items during `register_menu_items`:

```python
registry.add(
    MenuItem(
        key="orders.list",
        label="Orders",
        label_key="orders.nav.title",
        url="/orders/",
        icon="package",
        group="content",
        permissions=["orders.view"],
        order=20,
    )
)
```

`menu_registry.get_for_request(request, is_authenticated=..., roles=..., permissions=..., translate=...)` collects any per-request `add_provider` entries and delegates to `get_for_user(...)`, which filters by `requires_auth`, `roles` and `permissions` before sending — inaccessible leaf items are omitted, while a restricted parent with at least one visible child stays as a navigation container (see [Menus](/framework/menus)).

Render in a layout via `usePageProps`:

```tsx
import type { MenuItem } from "@simple-module-py/ui";
import { usePageProps } from "@simple-module-py/ui";

export function Sidebar() {
  const { menus } = usePageProps();
  return (
    <nav>
      {menus.sidebar.map((item: MenuItem) => (
        <a key={item.url} href={item.url}>
          {item.label}
        </a>
      ))}
    </nav>
  );
}
```

Labels are passed through as `item.label` — the module supplies the display string when it registers the item.

## Toasts

There is no `flash` shared prop. Pages fire toasts inside event handlers from their own typed API calls (`apiResult(api.POST(...))` from `@simple-module-py/ui/lib/api` and `pages/api.generated.ts`) or Inertia view-route submissions (`useForm().post(...)`), using `sonner` and `t(keys.<ns>.…)` (never `router.post("/api/…")`, which triggers `SM018`):

```tsx
import { useT } from "@simple-module-py/i18n";
import { apiResult } from "@simple-module-py/ui/lib/api";
import { toast } from "sonner";
import { api, type components } from "./api.generated";
import { keys } from "./i18n.generated";

type OrderCreate = components["schemas"]["OrderCreate"];

export function CreateOrderAction({ data }: { data: OrderCreate }) {
  const { t } = useT();

  async function handleCreate() {
    const result = await apiResult(api.POST("/api/orders/", { body: data }));
    if (result.ok) {
      // Add `create.success` and `create.failed` to `locales/en.json` and run `uv run smpy gen`.
      toast.success(t(keys.orders.create.success));
    } else {
      toast.error(result.detail ?? t(keys.orders.create.failed));
    }
  }

  return (
    <button type="button" onClick={handleCreate}>
      {t(keys.orders.create.submit_button)}
    </button>
  );
}
```

For Inertia form submissions targeting a view route (e.g. `form.post("/orders/")`), the Inertia config enables fastapi-inertia's `use_flash_errors`, which surfaces validation errors on the page's `errors` prop.

## `i18n` — the active messages

`useT` (from `@simple-module-py/i18n`, a re-export of react-i18next's `useTranslation`) exposes `t(key, params?)`:

```tsx
import { useT } from "@simple-module-py/i18n";

const { t } = useT();
t("orders.browse.title");
t("orders.items", { count: orders.length });   // pluralization
```

Each tab advertises its cached locale/audience via `X-SM-I18n`. A matching
Inertia visit receives `messages: null`; otherwise the server resends the catalog.
The client reloads `i18n` once if it receives a changed locale without messages.
The client side is `bootI18nFromInitialPage` and `subscribeI18nToNavigation(router)` from
`@simple-module-py/i18n/inertia`; call both in `createInertiaApp`'s `setup()` (this repo's host
and `smpy new` apps do).

The `i18n.messages` block is the **resolved locale's** translations merged across all modules. Switching the locale (via `<LocaleSwitcher />`, which POSTs to `/i18n/set-locale`) triggers a full-page navigation so the messages are re-fetched. The active locale and supported locales are on `usePage().props.i18n` (`locale`, `supportedLocales`).

## Extending shared props

Register a sync or async provider (`SharedPropsProvider`, typed as `Callable[["Request"], dict | Awaitable[dict]]` in `simple_module_hosting.frontend.shared_props`, also re-exported from `simple_module_hosting`) with `register_inertia_shared_provider(app, provider)` from a module lifecycle hook (typically `on_startup` or `register_settings`):

```python
from fastapi import FastAPI
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_hosting.frontend.shared_props import (
    SharedPropsProvider,
    register_inertia_shared_provider,
)
from starlette.requests import Request


async def billing_shared_props(request: Request) -> dict:
    # Return a cheap, total dict; keep keys module-namespaced.
    # `count_unpaid_invoices` is your module's own helper function.
    unpaid = await count_unpaid_invoices(request)
    return {"billingBadge": {"unpaidInvoices": unpaid}}


class BillingModule(ModuleBase):
    meta = ModuleMeta(name="Billing")

    async def on_startup(self, app: FastAPI) -> None:
        provider: SharedPropsProvider = billing_shared_props
        register_inertia_shared_provider(app, provider)
```

It runs once when shared props are resolved, and its returned dict is merged after the initial built-in props (`auth`, `menus`, `menuGroups`, `i18n`, `nativePrefixes`, and `csrfToken` when authenticated). Ordinary providers cannot overwrite keys already populated by built-ins or earlier providers; provider failures are logged and skipped. Hosting fills default `homeUrl` and `branding` values *after* normal providers run if no provider supplied them, so a provider may supply those two keys.

Avoid top-level key collisions with page-level props as well: Inertia merges a view endpoint's `inertia.render(page, props)` dict over shared props on the same top-level key. If a shared provider uses a generic key such as `"invoices"` or `"notifications"` (for example with `MenuItem.badge_prop`), a page returning `{"invoices": [...]}` overwrites the shared object on that page and hides the badge. Use a dedicated, module-namespaced shared key such as `billingBadge.unpaidInvoices` instead.

On the client, a module-specific shared prop is read with `usePageProps<{ billingBadge: { unpaidInvoices: number } }>()`; props every app needs belong in `SharedProps` (`packages/ui/src/types.ts`).

### Explicit host replacements

In the host's [customize callback](../framework/lifecycle.md#host-overrides),
use `replace_inertia_shared_prop` from `simple_module_hosting`:

```python
from simple_module_hosting import replace_inertia_shared_prop


def customize(app):
    replace_inertia_shared_prop(app, "branding", lambda request: {"appName": "Host"})
```

The sync or async callable returns the value for one key, not a props dict.
Replacements run after built-in props, normal providers and the default
`homeUrl`, so an explicitly replaced key wins even over a later normal
provider. A second explicit replacement of the same key wins. Ordinary
providers still cannot overwrite existing keys. Framework keys such as `auth`
may also be replaced explicitly; the host owns the replacement's contract.
This only changes the page payload, not backend permission checks.

Provider keys are request-dependent and cannot be validated at boot. A missing
replacement target raises `KeyError` when shared props resolve; replacement
provider failures also propagate instead of restoring the old value silently.
