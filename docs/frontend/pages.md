# Pages & discovery

Every `.tsx` file under `modules/<name>/<name>/pages/` is an Inertia page, automatically discovered by `make gen-pages` and resolvable from server-side `inertia.render(...)` calls.

## Page keys

The server identifies a page by a **key**: `"<ModuleName>/<PageName>"`.

| File | Page key |
|---|---|
| `modules/orders/orders/pages/Browse.tsx` | `"Orders/Browse"` |
| `modules/orders/orders/pages/Create.tsx` | `"Orders/Create"` |
| `modules/orders/orders/pages/admin/Settings.tsx` | `"Orders/admin/Settings"` |
| `modules/blog_posts/blog_posts/pages/Edit.tsx` | `"BlogPosts/Edit"` |
| `host/client_app/pages/Landing.tsx` | `"Landing"` (host-level, no namespace) |

- **`<ModuleName>`** is the module's `ModuleMeta.name` — by convention the **PascalCase** of the module's package directory: `blog_posts` → `BlogPosts`, `file_storage` → `FileStorage`.
- **`<PageName>`** is the path under `pages/` minus `.tsx`. Subdirectories become slashes: `admin/Settings.tsx` → `admin/Settings`.
- **Host-level pages** live under `host/client_app/pages/` and use just the page name without a namespace prefix.

## Rendering

```python
# In an endpoint
return await inertia.render(
    "Orders/Browse",
    props={"items": [...]},
)
```

The key must resolve against the page map built from `modules.generated.ts`. Mismatches produce:

- **`SM003`** (warning; informational when render targets are unresolved) — the `.tsx` file exists, but no resolved `inertia.render()` call in the module references it. Check unresolved targets before treating the page as orphaned.
- **`SM004`** (warning) — an `inertia.render("Orders/Unknown", ...)` call exists, but there's no matching `.tsx` file. You'll get a runtime error when a user hits that route.

Both fire at app boot.

## Shared components and helpers

Not every `.tsx` under `pages/` is a page, but the generator cannot tell a component from one by name. Keep components, hooks and helpers that several pages share in **`<module>/ui/`**, next to `pages/`, and import them with a relative path:

```tsx
// modules/orders/orders/pages/Browse.tsx
import { StatusBadge } from "../ui/components/StatusBadge";
```

This is how `file_storage` and `background_tasks` lay out their pages. A `StatusBadge.tsx` left directly in `pages/` is reported as `SM003` ("no matching `inertia.render()` found"), and the suggested fix, adding a route, is the wrong one for a component. Two things are never reported by `SM003` as pages: files ending `.test.tsx` / `.spec.tsx` (also kept out of the Vite page glob), and anything below a **lowercase** subfolder of `pages/` (`pages/components/`, `pages/hooks/`; the diagnostic skips these, but Vite still globs them into the page map). `ui/` is the convention; the lowercase subfolder is the escape hatch for a helper used by one page.

## The generation pipeline

`make gen-pages` (invoked automatically by `make dev` before starting Vite) runs `smpy host gen-pages --host-dir=host/client_app` (`simple_module_hosting.frontend.manifest.write_module_pages_manifest`). It:

1. Discovers every installed module's page directory.
2. Emits one `import.meta.glob` call per module, keyed by the module's `meta.name`.
3. Writes three files to `host/client_app/`:
   - `modules.generated.ts` — exports `moduleGlobs` (a `Record<ModuleName, Record<filePath, loader>>`).
   - `modules.manifest.json` — name → absolute pages dir, used by Vite and diagnostics.
   - `modules.generated.css` — `@source` entries for wheel-installed module pages.

These files are **regenerated on every `make dev` run** (only rewritten when content changes) and are **gitignored**. Never hand-edit them.

```ts
// host/client_app/modules.generated.ts  (generated)
export const moduleGlobs: Record<string, Record<string, () => Promise<PageModule>>> = {
  "Orders": import.meta.glob<PageModule>("../../modules/orders/orders/pages/**/*.tsx"),
  // ...
};
```

`host/client_app/pages.ts` (hand-written) turns `moduleGlobs` plus the host's own `./pages/**/*.tsx` glob into a `{ "<ModuleName>/<PageName>": loader }` map and exports the `resolvePage(name)` used by Inertia. Vite resolves these imports normally at build time and HMR-watches them in dev.

## Writing a page

A minimal page:

```tsx
// modules/orders/orders/pages/Browse.tsx
import { useT } from "@simple-module-py/i18n";
import { SectionTitle } from "@simple-module-py/ui/components/SectionTitle";
import type { components } from "./api.generated";
import { keys } from "./i18n.generated";

type OrderOut = components["schemas"]["OrderOut"];

interface BrowseProps {
  items: OrderOut[];
}

export default function Browse({ items }: BrowseProps) {
  const { t } = useT();
  return (
    <>
      <SectionTitle>{t(keys.orders.browse.title)}</SectionTitle>
      <ul>
        {items.map((o) => (
          <li key={o.id}>
            {o.name}
            {o.description ? ` — ${o.description}` : ""}
          </li>
        ))}
      </ul>
    </>
  );
}
```

- `export default` is **required** — Inertia's resolver expects a default export.
- Props are passed from the server; type them as the component's argument (`function Browse({ items }: Props)`).
- Use `useT()` from `@simple-module-py/i18n` for translations. `usePage().props.auth` / `.menus` are already typed (shared props); a component that also needs the page's own props calls `usePageProps<Props>()` from `@simple-module-py/ui`.

## Subdirectories

Organize larger modules into subdirectories. The page key uses forward slashes:

```
modules/orders/orders/pages/
├── Browse.tsx
├── admin/
│   ├── Dashboard.tsx      → "Orders/admin/Dashboard"
│   └── Settings.tsx       → "Orders/admin/Settings"
└── customer/
    └── Portal.tsx         → "Orders/customer/Portal"
```

## Layouts

Shared layouts live in `packages/ui/src/layouts/`. Use them via JSX composition:

```tsx
import { AuthenticatedLayout, PageShell } from "@simple-module-py/ui";

export default function Browse({ items }: { items: OrderOut[] }) {
  return (
    <AuthenticatedLayout>
      <PageShell title="Orders">
        ...
      </PageShell>
    </AuthenticatedLayout>
  );
}
```

Or use Inertia's persistent-layout pattern for layouts that survive navigation:

```tsx
Browse.layout = (page: ReactNode) => <AuthenticatedLayout>{page}</AuthenticatedLayout>;
```

The second form re-uses the layout instance across navigations — good for layouts with expensive setup or local state you want preserved. The array form `Browse.layout = [AuthenticatedLayout];` is what the module scaffold (`smpy create-module`) and the in-repo modules use. The host sets no default layout: a page that assigns none renders bare, without the sidebar or header.

### Which layout

| Layout | For |
|---|---|
| `PublicLayout` | Anonymous pages — landing, marketing, authored content. |
| `AuthenticatedLayout` | Signed-in application screens. |
| `AdminLayout` | Screens in the admin section under `/admin`. |

`PublicLayout` renders `menus.navbar` on desktop and in its mobile menu. Add
items via `register_menu_items` with `section=MenuSection.NAVBAR` and set
`requires_auth=False` for links that visitors should see before signing in.
The demo host registers its Docs, Modules and GitHub links explicitly. Apps
with no navbar items visible to a visitor show only the built-in layout controls.

`AdminLayout` renders the admin sidebar (`MenuSection.ADMIN_SIDEBAR`) with its own darker theme and a badge linking back to `/admin`. Pick it for a page whose URL is under `/admin` and whose menu entry registers into `ADMIN_SIDEBAR` — those three move together, and changing one leaves a page whose sidebar no longer lists it.

### Custom drawer breakpoints

Custom layouts can import `useDrawerA11y` and the `DrawerA11yOptions` type from
`@simple-module-py/ui` or `@simple-module-py/ui/layouts/useDrawerA11y`:

```tsx
import { useDrawerA11y } from '@simple-module-py/ui/layouts/useDrawerA11y';

useDrawerA11y(open, closeDrawer, drawerRef, {
  desktopQuery: '(min-width: 48rem)',
});
```

The optional fourth argument defaults to `(min-width: 64rem)`, matching the
built-in sidebar's Tailwind `lg` breakpoint. Set `desktopQuery` to the media
query where your own CSS docks or hides the drawer. Below that breakpoint, an
open drawer traps focus, closes on Escape and locks body scrolling. Closing,
unmounting or crossing to desktop restores the previous scroll style and returns
focus to the opener; crossing to desktop also calls `closeDrawer`. Closed mobile
drawers are inert and hidden from assistive technology, while desktop sidebars
remain accessible.

An inline options object is safe: the hook subscribes by query string value.
Keep `closeDrawer` stable with `useCallback` to avoid restarting focus handling
on unrelated renders. The hook manages focus and visibility; your layout still
supplies the drawer's dialog role, accessible label and modal state when open.

### The app chrome

Both signed-in layouts sit under a topbar carrying a breadcrumb, search, the ⌘K command palette and the locale switcher. Pages get all of it with no per-page wiring:

- **The breadcrumb** takes its section from the menu registry and its leaf from the page's own `PageShell title`, reported up through context. No route table to drift.
- **The ⌘K palette** indexes both the app and admin sidebars, deduped by url. Both are filtered by roles and permissions server-side, so it can never offer a destination that would 403. It opens on exactly Ctrl/⌘+K: Shift and Alt variants are left to modules (the chat drawer uses Ctrl/⌘+Shift+K).
- **The sidebar active state** compares paths segment-wise, so `/users` cannot claim `/users-archive`.

Chrome height is published as the `--app-chrome-h` CSS custom property. A full-height pane should size against that rather than hardcoding a pixel value — the topbar and the mobile bar are mutually exclusive and both feed it.

### `PageShell` props

| Prop | Purpose |
|---|---|
| `title` | Page heading (`<h1>`) and the breadcrumb / phone-bar leaf. |
| `description` | Optional sub-heading (`ReactNode`). |
| `leading` | Rendered before `title` (avatar, status dot, icon tile). |
| `badge` | Rendered beside `title` (e.g. a status pill). |
| `actions` | Right-aligned header controls (hidden on `< sm` when `mobileAction` is set). |
| `mobileAction` | Compact `{ label, href?, onClick? }` control shown in the phone bar instead of duplicating `actions`. |
| `back` | Href for the phone bar's back chevron (detail pages point back to their index). |
| `mono` | Render the phone bar's title in monospace. |
| `titleClassName` | Classes merged onto the `<h1>` heading (e.g. `font-mono` for task names or ids). |
| `maxWidth` | `'screen-xl'` (default) or `'full'`. |
| `fill` | Grow the shell to fill viewport height on `lg` (`min-h-[calc(100vh-var(--app-chrome-h))]`) so an inner surface can use `lg:flex-1`. |
| `section` | The sidebar section URL this page belongs to — see below. |

`section` is a fallback for pages whose own URL matches **no** visible sidebar entry (when the URL already matches a visible entry, the URL match takes precedence and `section` is ignored). For example, if a detail or sub-feature page lives at an unmounted path like `/admin/roles/{id}` while logically belonging under `/admin/permissions/`, passing `section="/admin/permissions/"` highlights that sidebar entry and attaches it as the parent breadcrumb.

It is resolved against the **visible** menu, so a page never offers a parent crumb the viewer would be refused at. Leave it unset for a page reachable by people who may not have the parent entry at all — Profile is deliberately section-less for that reason.

## Shared components

`packages/ui` (`@simple-module-py/ui`) is a shared shadcn-based component library. It's a proper npm workspace — import via its package name, never relative paths.

Top-level helpers, layouts, and common composite primitives (`PageShell`, `StatCard`, `ConfirmActionDialog`, `FilterPills`, `PaginationBar`, `ModuleTabs`, `SectionTitle`, `SegmentedControl`, `AuthenticatedLayout`, `usePageProps`, `apiFetch`, `apiResult`, etc.) are exported from `@simple-module-py/ui` as well as by subpath (`@simple-module-py/ui/components/...`, `@simple-module-py/ui/layouts/...`). Shadcn primitives (`@simple-module-py/ui/components/ui/...`) and subpath-only components (`EmptyState`, `FormError`, `CopyableId`, `InlineBanner`, `TableEmptyRow`) are imported via their subpath — prefer subpath imports in module pages for consistency with the scaffold:

```tsx
// ✅
import { Button } from "@simple-module-py/ui/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@simple-module-py/ui/components/ui/native-select";
import { StatCard } from "@simple-module-py/ui/components/StatCard";
import { EmptyState } from "@simple-module-py/ui/components/EmptyState";
import { AuthenticatedLayout } from "@simple-module-py/ui/layouts/AuthenticatedLayout";

// ❌
import { Button } from "../../../../packages/ui/src/components/ui/button";
```

The package's `exports` map resolves `@simple-module-py/ui/*` in built hosts and tests (the framework repository also maps workspace sources in `host/client_app/tsconfig.json`), while `smpy host typecheck` supplies `#host/*` mappings in generated module tsconfigs.

### Tables on phones

A wide `Table` scrolls sideways and hides its last columns (usually the actions).
Pass `stacked` and label each cell: below `sm` every row becomes a card of
"label: value" lines, the header row stays for screen readers, and nothing needs
a horizontal swipe. From `sm` up nothing changes.

```tsx
<Table stacked>
  <TableHeader>…</TableHeader>
  <TableBody>
    <TableRow>
      <TableCell label={t(keys.members.table_email)}>{m.email}</TableCell>
      <TableCell label={t(keys.members.table_role)}>…</TableCell>
      <TableCell className="text-right max-sm:justify-end">{/* actions: no label */}</TableCell>
    </TableRow>
  </TableBody>
</Table>
```

Use it for admin lists whose rows carry actions or controls. Put a width on a
select through `wrapperClassName`, and give each in-row control an `aria-label`
naming the row. Tables of two or three short columns need no change.

### `@simple-module-py/ui` component reference

| Component | Import path | Key props & notes |
|---|---|---|
| `StatCard` | `@simple-module-py/ui/components/StatCard` (or root) | `label`, `value`, `icon?`, `delta?`, `deltaTone?` (`'success' \| 'info' \| 'warning' \| 'destructive' \| 'secondary'`), `suffix?`, `tone?` (`'default' \| 'warning' \| 'destructive'`), `valueClassName?`, `className?` |
| `EmptyState` | `@simple-module-py/ui/components/EmptyState` | `icon`, `title`, `description?`, `action?`, `className?` — standard empty list panel |
| `FormError` | `@simple-module-py/ui/components/FormError` | `errors` (the `useForm` errors), `className?` — renders `errors.general`, the validation error of no single field; put one in every form |
| `ConfirmActionDialog` | `@simple-module-py/ui/components/ConfirmActionDialog` (or root) | `open`, `onOpenChange`, `onCloseAutoFocus?`, `tone?` (`'destructive' \| 'primary'`), `icon`, `title`, `description`, `confirmLabel`, `cancelLabel`, `onConfirm`, `busy?`, `confirmText?`, `children?` |
| `FilterPills` | `@simple-module-py/ui/components/FilterPills` (or root) | `options` (`{ value, label }[]`), `value`, `onChange`, `className?` |
| `PaginationBar` | `@simple-module-py/ui/components/PaginationBar` (or root) | `page`, `perPage`, `total`, `onPageChange`, `hideWhenSinglePage?`, `className?` |
| `ModuleTabs` | `@simple-module-py/ui/components/ModuleTabs` (or root) | `section?` (`'sidebar' \| 'adminSidebar'`) — renders parent/child menu entries as tabs |
| `SectionTitle` | `@simple-module-py/ui/components/SectionTitle` (or root) | `children`, `description?`, `right?`, `as?` (`'h2' \| 'h3'`), `ref?`, `tabIndex?`, `className?` |
| `SegmentedControl` | `@simple-module-py/ui/components/SegmentedControl` (or root) | `value`, `onChange`, `options`, `'aria-label'`, `size?` (`'sm' \| 'md'`), `className?` |
| `CopyableId` | `@simple-module-py/ui/components/CopyableId` | `value`, `label?`, `title?`, `className?` — monospace click-to-copy chip |
| `InlineBanner` | `@simple-module-py/ui/components/InlineBanner` | `icon`, `tone?` (`'info' \| 'warning'`), `title`, `description?`, `action?`, `align?` (`'center' \| 'start'`), `className?` |
| `NativeSelect` | `@simple-module-py/ui/components/ui/native-select` | `wrapperClassName?`, `size?` (`'sm' \| 'default'`), plus `<select>` props (`NativeSelectOption`, `NativeSelectOptGroup`). Put width classes (e.g. `w-full`) on `wrapperClassName`, not `className`, because the outer wrapper is `w-fit`. |

## Module-scoped CSS

If your module needs its own CSS (beyond Tailwind classes), put it in `modules/<name>/<name>/pages/<name>.css` and import it from the page:

```tsx
import "./Browse.css";
```

`make gen-pages` also emits `modules.generated.css` with Tailwind `@source` entries for wheel-installed module pages (in-repo modules are already covered by the static `@source` glob in `host/client_app/styles.css`).

## Page-level TypeScript

The host generates module typecheck configs unless a module supplies a `tsconfig.json` override; page files can import across module boundaries (from `<other_module>/contracts`) freely. Cross-module imports from anything *other than* `contracts` is a code smell — you're reaching into implementation details.

## Testing pages

In the framework repository, React tests use Vitest + Testing Library, configured in the repo-root `vitest.config.mts` + `vitest.setup.ts` and run via `npm test` (`make test-js`). Module frontend tests live under `modules/<name>/tests-js/` — see [JS / TSX tests](/testing/overview#js-tsx-tests) for the full project discovery matrix and scaffolded-app setup. A minimal module page test:

```tsx
// modules/orders/tests-js/orders_Browse.test.tsx
import { configureI18n } from "@simple-module-py/i18n";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

configureI18n({ locale: "en", messages: {} });
vi.mock("@inertiajs/react", () => ({
  Head: () => null,
  Link: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
  router: { reload: vi.fn() },
  usePage: () => ({ props: {} }),
}));

import Browse from "../orders/pages/Browse";

describe("orders Browse", () => {
  it("renders orders", () => {
    render(<Browse items={[{ id: 1, name: "Widget", is_active: true }]} />);
    expect(screen.getByText(/Widget/)).toBeInTheDocument();
  });
});
```

For components that read shared props (`useT`, `usePage`), configure i18n or mock the source module (`vi.mock("@simple-module-py/i18n", ...)` / `vi.mock("@inertiajs/react", ...)`) — see `packages/ui/src/components/LocaleSwitcher.test.tsx` and `modules/sharing/tests-js/sharing_Admin.test.tsx`.
