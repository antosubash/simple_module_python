---
name: simple-module-inertia-pages
description: Use when adding or debugging an Inertia.js page in a simple_module_python module — TSX file naming, the inertia.render() namespace, shared props (auth, menus, i18n), or why a page renders blank or fires SM003/SM004. Triggers on "inertia.render", "page not found", "auth.user is null", "InertiaDep", or any edit involving pages/*.tsx in a module.
---

# simple_module_python: Inertia pages

## Render key → file mapping

`inertia.render("<Namespace>/<PageName>", props)` resolves to a single `.tsx` file. The mapping is exact and case-sensitive:

| Source | Render call | File location |
|---|---|---|
| Module page | `inertia.render("Orders/List", ...)` | `<module_pkg>/orders/pages/List.tsx` |
| Module page (snake-case dir) | `inertia.render("BlogPosts/Index", ...)` | `<module_pkg>/blog_posts/pages/Index.tsx` |
| Host page | `inertia.render("Landing", ...)` | `<host>/client_app/pages/Landing.tsx` |

The namespace is **`ModuleMeta.name`** — by default the PascalCase of the module's directory name (the scaffolder runs `to_pascal_case`), not the file system path. Directory `blog_posts` → `BlogPosts`. The manifest generator keys each module's glob by `meta.name` (`compute_module_pages` in `simple_module_hosting/frontend/manifest.py`), and `smpy host gen-pages` wires up Vite's `import.meta.glob` so the resolver (`host/client_app/pages.ts`) maps `"<meta.name>/<PageName>"` → the page module. A `.tsx` under a subdirectory of `pages/` is keyed by its relative path (`pages/admin/Edit.tsx` → `"<meta.name>/admin/Edit"`).

After adding or renaming a `.tsx`, regenerate the manifest:

```bash
uv run smpy gen  # also runs during install/dev/build
```

Boot regenerates it too; mid-session adds need the manual call before HMR sees them.

## Frontend extensions

To extend another page, ship one optional `<package>/ui/extensions.ts` or `.tsx`
exporting synchronous `register(registry: ExtensionRegistry)`. Import the type,
`slots` and any runtime helpers from `@simple-module-py/ui/extensions`.
`smpy gen` discovers installed/selected modules, including those without pages,
and emits `registerModuleExtensions` in dependency order. The host calls it with
`extensions` once before `createInertiaApp`, then wraps Inertia's App in
`ExtensionsProvider` and `LayoutComponentsProvider`. New scaffolded hosts do this
already; existing hosts need the wiring described in the frontend extension docs.

- `registry.registerSlot(slots.usersEditPanels, { id, order, permission, component })`
  supplies a panel receiving `{ userId: string }`.
- `slots.tenantsSettingsSections` supplies a section receiving `{ tenant: { id, name, slug } }`.
- `slots.topbarActions` supplies an action control in `AppTopbar` and `MobileBar`, receiving `{ surface?: 'desktop' | 'mobile' }` (mounts only the active surface once the client resolves the breakpoint; keep mobile contributions compact or return `null`).
- Lower order renders first, default zero; ties keep registration order. IDs are
  unique per slot. Set `fallback` to a skeleton matching a lazy panel's dimensions.
  Optional permission checks use the current shared auth props
  and only control visibility; backend routes still enforce permissions/tenancy.
- `registerLayout('UserMenu' | 'Topbar', component)` replaces default chrome.
- `registerIcon(name, component)` adds icons; built-in names retain their glyphs.
- `registerFieldRenderer(control, component)` supplies a settings control receiving
  `{ field, value, onChange, id }`. Declare the hint with
  `json_schema_extra={"control": "my_module.control"}`. Unknown hints use defaults;
  secret fields stay masked until the user starts a new value.

Keep registration entries small and use `React.lazy` for heavy components.
Slots/field inputs supply Suspense boundaries; lazy chrome supplies its own.
Register before render, reload the document after editing registrations, and
translate contribution text using `t(keys...)`. Layouts and field renderers use
the last registration, so hosts can register after modules to choose replacements.

## Shared props (no setup needed)

`InertiaLayoutDataMiddleware` prepares these for every page render (lazily: a JSON `/api` call never builds them; code that renders outside `InertiaDep` awaits `resolve_inertia_shared(request)` from `simple_module_hosting.frontend.inertia_deps`):

| Prop | Shape | Populated from |
|---|---|---|
| `auth.user` | object or `null` | A `principal_serializer` callable on `app.state` (registered by the `auth` module's `register_settings`) |
| `auth.isAuthenticated` | bool | `request.state.user` presence |
| `auth.permissions` | string[] | Roles → permissions expansion via the framework's permission registry |
| `menus` | `{ sidebar, adminSidebar, navbar, userDropdown }` | All modules' `register_menu_items()` output, filtered, ordered by group, children nested under `children` |
| `menuGroups` | `{ sidebar?, adminSidebar?, ... }` of `{key, label, icon, order}[]` | Groups with visible entries, in display order |
| `i18n` | `{ locale, supportedLocales, audience, messages }` | Active locale (`request.state.locale`) + flattened message bundle for that locale and audience (`messages` is `null` on an Inertia visit whose `X-SM-I18n` header reports the same locale and audience; the host client sends it per tab) |

**Typing them in TSX.** A page receives its own props as typed component arguments (`export default function Browse({ items }: Props)`). Shared props are typed globally: `usePage().props.auth` is already a `SharedProps['auth']`. Components and layouts that need page props too use `usePageProps<Props>()` from `@simple-module-py/ui` (it returns `Props & SharedProps & { errors }`). Never write `usePage<{ props: X }>().props as unknown as X`; `make lint` rejects `as unknown as` outside tests unless the line carries `// cast-ok: <reason>`.

Module render keys may be literal `inertia.render("MetaName/Page")`: the hardcoded-string
checker verifies the module identity and existing TSX file, including nested pages
and excluding tests. Existing `PAGE_*` constants still work; no new aliases are needed.

**Page layout.** A declared `ModuleMeta.admin = AdminSurface(...)` supplies `AdminLayout` through generated page loaders when the destination is under its prefix. Run `make gen-pages`; existing host resolvers work. Explicit `Page.layout` (including `[]` or `null`) wins. Without a surface or explicit layout, a page renders without the sidebar, header and footer. Signed-in screens end the file with `Browse.layout = [AuthenticatedLayout];` (import from `@simple-module-py/ui/layouts/AuthenticatedLayout`); `/admin/*` pages use `AdminLayout`, public ones `PublicLayout`. The module scaffold generates this.

**`auth.user` is `None` when no `principal_serializer` is registered**, even if the user is authenticated. The framework can't know the shape of your user object. The `auth` module registers the callable during `register_settings(app)` (`modules/auth/auth/module.py`):

```python
def _serialize_principal(user: UserContext) -> dict:
    return {"id": user.id, "name": user.name, "email": user.email, "roles": user.roles}


class AuthModule(ModuleBase):
    def register_settings(self, app: FastAPI) -> None:
        app.state.principal_serializer = _serialize_principal
```

## Endpoint pattern

Use `InertiaDep` from `simple_module_hosting.frontend.inertia_deps` — it injects an `Inertia` instance with shared props already attached:

```python
# orders/web/endpoints/views.py
from fastapi import APIRouter
from simple_module_hosting.frontend.inertia_deps import InertiaDep

router = APIRouter()


@router.get("/")
async def list_orders(inertia: InertiaDep, service: OrdersServiceDep):
    return await inertia.render("Orders/List", {"orders": await service.list()})
```

The `view_router` (mounted at `view_prefix`) is for HTML/Inertia. The `api_router` (mounted at `route_prefix`, e.g. `/api/orders`) is for JSON. Don't mix them.

## Inertia POST/PUT/DELETE → JSON `/api/*` is broken

Inertia's `router.post(...)` / `.patch(...)` / `.put(...)` / `.delete(...)` expects an Inertia response back, not JSON. If a page calls `router.post("/api/orders", ...)`, Inertia rejects the JSON response and the form silently fails.

Two fixes, in preference order:

1. **Stay Inertia-native** — point the call at a *view* endpoint (under `view_prefix`, e.g. `/orders/...`) that returns `RedirectResponse(..., status_code=303)`. Inertia follows the redirect and re-renders the page.
2. **Need the JSON payload back** — call the `/api/*` endpoint through the module's typed client, `pages/api.generated.ts`, instead of Inertia's `router` or a raw `fetch()`:

```tsx
import { apiResult } from "@simple-module-py/ui/lib/api";
import { api } from "./api.generated";

const result = await apiResult(api.POST("/api/orders/", { body: payload }));
if (!result.ok) return setError(result.detail ?? t(keys.orders.errors.generic));
result.data; // typed from the route's response_model
```

`SM018` warns when it spots Inertia `router.{post,patch,put,delete}()` targeting `/api/*` paths.

The typed client (#504):

- **Client and types are generated together.** `pages/api.generated.ts` comes from the module's routes — `smpy gen` refreshes existing files after endpoint/DTO changes; run `smpy openapi gen-types --module <pkg>` once to opt in (`make gen-api-types` in the framework repo), and commit it. Import `api` from it; a separate `api.ts` is only for custom client logic and is never overwritten by generation. Never edit the generated file. A route without `response_model` (or a return annotation) generates an `unknown` body.
- **One result shape.** `apiResult(...)` resolves to `{ ok, status, headers, data, detail, fieldErrors, error }`: `headers` is the response's `Headers` on both success and failure (e.g. `result.headers.get('Retry-After')` on a 429 or `.get('Location')` on a 201), `detail` is the server's string `detail` (a message or a stable code), and `fieldErrors` maps a 422's last `loc` element to its last nonblank message, worded for end users and translated (`ui.validation.*`). A network failure is `status: 0` with empty `Headers` — it never throws. `useApiErrorToast(fallbackKey)` toasts `detail ?? t(fallbackKey)`; the framework's own 401 ("Not authenticated") on a signed-in page toasts "session expired" with a Sign in button. Put `<FormError errors={form.errors} />` in every form: an error of no single field arrives as `errors.general`.
- **CSRF is automatic.** Signed-in sessions get a `csrfToken` shared prop; the client sends it as `X-CSRF-Token` on POST/PUT/PATCH/DELETE to the same origin, so declaring `RequiresCsrf` is the module's only CSRF step. The token survives `only`/`except` partial reloads and is read afresh per call after login/logout; do not pin a page token in manual headers. Anonymous pages get no shared token; anonymous authentication forms expose their session token explicitly.
- **Off-schema calls** (another module's route, a server-supplied URL, multipart uploads, `/setup/*`) use `apiFetch<T>(url, { method, json })` — same conventions and result shape, untyped.
- **Reuse generated DTOs** for prop types: `type Item = components["schemas"]["OrderOut"]` (see *Typing them in TSX* above for how props are typed).

## Other gotchas

- **Translated strings in props built at module scope.** `const labels = { title: t("orders.title") }` freezes against the first render's locale — build per-request translations inside the handler or via shared props.
- **Imported a page TSX from another page.** Manifest-wired pages break if you import them directly; production builds drop the side-effect imports.
- **Pages exist but are unreachable in the UI (`SM019`).** A module with a non-empty `view_prefix` and conventional views or a `register_routes` override, but neither `register_menu_items`, `register_permissions` nor a `permissions` catalogue, ships pages with no sidebar entry and no role-editor visibility. Add a menu item, register permissions, or clear `view_prefix` if it's API-only.

## Related skills

- **simple-module-creating** — where the PascalCase rule originates (matching `ModuleMeta.name`)
- **simple-module-doctor** — full reference for `SM003` / `SM004` / `SM018` / `SM019`
- **simple-module-page-perf** — auditing a page's speed, N+1s, deferred props and loading UX
