# Menus

Modules contribute navigation entries through `register_menu_items(registry)`.
The `MenuRegistry` (`simple_module_core.web.menu`) filters them per request,
orders them, groups them and nests them on the server, so every render site
(sidebar, topbar, command palette) receives finished data.

## Sections

| Section | Where it renders |
|---|---|
| `MenuSection.SIDEBAR` | The app sidebar (`SidebarLayout`) |
| `MenuSection.ADMIN_SIDEBAR` | The admin sidebar (`AdminLayout`). Screens served by an `AdminSurface` belong here |
| `MenuSection.NAVBAR` | The public site's top navigation. Pass `requires_auth=False`: the default `True` hides the entry from anonymous visitors, who are the ones who see this bar (`SM043` warns) |
| `MenuSection.USER_DROPDOWN` | The account menu (Profile, Logout) |

## Icons

`MenuItem.icon` takes one of these names (the `NavIcon` component's built-in set):

`activity`, `alert-circle`, `archive`, `bar-chart-3`, `bell`, `bookmark`, `box`, `briefcase`, `calendar`, `camera`, `check`, `chevron-down`, `chevron-right`, `clock`, `cloud`, `code`, `cog`, `copy`, `cpu`, `credit-card`, `database`, `download`, `edit`, `eye`, `eye-off`, `file`, `file-text`, `files`, `filter`, `flag`, `folder`, `gift`, `globe`, `heart`, `home`, `image`, `inbox`, `info`, `key`, `layers`, `layout`, `link`, `list`, `lock`, `log-out`, `mail`, `map`, `menu`, `message-square`, `package`, `palette`, `pencil`, `plus`, `refresh-cw`, `save`, `scroll-text`, `search`, `send`, `server`, `settings`, `share`, `shield`, `shield-check`, `shopping-bag`, `shopping-cart`, `sparkles`, `star`, `stethoscope`, `tag`, `terminal`, `trash`, `upload`, `user`, `users`, `x`, `zap`

Anything else renders without an icon, logs `Unknown navigation icon` in the browser console, and `SM044` warns at a dev boot. A lucide icon outside the list (`ticket`, say) needs `registerIcon('my_module.ticket', TicketIcon)` in the app's client code ([extensions](/frontend/extensions)); `SM044` skips names it finds in a `registerIcon('…')` call and names containing a `.`.

## Groups

Groups are registered once, with their own order and a translated label. The
framework registers the canonical set; use these keys before inventing a group:

| Section | `group=` | Label | Order | Use for |
|---|---|---|---|---|
| sidebar | `content` | Content | 200 | Things users author or store: articles, pages, files |
| sidebar | `engagement` | Engagement | 300 | Reaching people: newsletters, events |
| sidebar | `organisation` | Organisation | 400 | The current organisation: members, its settings, billing |
| adminSidebar | `access` | Access | 100 | Users, roles, permissions, tokens, tenants |
| adminSidebar | `appearance` | Appearance | 200 | Branding, themes |
| adminSidebar | `data` | Data | 300 | Record types, collections, reference data |
| adminSidebar | `system` | System | 900 | Settings, jobs, logs, audit, diagnostics |

Items without a `group` render first, without a header (Dashboard, for example).

`order` sorts items **within** their group; the group's own order decides where
the group sits. A module never has to pick a number that fits around other
modules.

```python
from simple_module_core.web.menu import MenuItem


def register_menu_items(self, registry):
    registry.add(
        MenuItem(
            key="orders.orders",
            label="Orders",
            label_key="orders.menu.orders",
            url="/orders/",
            icon="package",
            group="content",
            order=10,
            permissions=["orders.view"],
        )
    )
```

A module that needs a group of its own registers it, with its label in its own
catalog:

```python
from simple_module_core.web.menu import MenuGroup

registry.add_group(
    MenuGroup(key="sales", label="Sales", label_key="orders.menu.group_sales", order=250)
)
```

### How `group` is resolved

1. An exact registered key in the item's section (`"system"`).
2. Otherwise a case-insensitive match on a registered group's key or English
   label, so a module written before groups existed (`group="System"`) still
   lands in the canonical group instead of opening a second "System" header.
3. Otherwise an ad-hoc group labelled with the string (translated through
   `group_key`), placed after every registered group of the section. `SM037`
   warns about it.

`AdminSurface.menu_group` resolves the same way.

## Nesting

Give an entry a stable `key` (`<module>.<entry>`) and point secondary screens at
it with `parent`. Nesting is one level deep.

```python
registry.add_many(
    [
        MenuItem(
            key="newsletter.campaigns", label="Newsletter", url="/newsletter/", group="engagement"
        ),
        MenuItem(
            key="newsletter.segments",
            parent="newsletter.campaigns",
            label="Segments",
            url="/newsletter/segments",
        ),
        MenuItem(
            key="newsletter.import",
            parent="newsletter.campaigns",
            label="Import",
            url="/newsletter/import",
        ),
    ]
)
```

- A child takes its parent's section and group.
- Filtering happens before nesting. A parent the user cannot open, with a child
  they can, renders as a container that links to its first visible child.
- A child whose parent is missing (not registered, or a provider item not
  emitted this request) renders at the top level of its own group.
- Provider items (`registry.add_provider`) can be parents or children of static
  items.

The sidebar shows children under their parent when the current page is the
parent or one of its children, or when the user opens it with the chevron. A
page can show the same entries as tabs:

```tsx
import { ModuleTabs } from "@simple-module-py/ui";

export default function Segments() {
  return (
    <>
      <ModuleTabs />
      {/* page body */}
    </>
  );
}
```

`ModuleTabs` renders nothing on a page whose entry has no parent or children.

## Badges

Set `badge_prop` on a `MenuItem` to a dotted path into Inertia shared props
using a dedicated, collision-free top-level key such as `<module>Badge.<metric>`
(for example `"billingBadge.unpaidInvoices"`):

```python
registry.add(
    MenuItem(
        key="billing.invoices",
        label="Invoices",
        url="/billing/invoices/",
        icon="file-text",
        badge_prop="billingBadge.unpaidInvoices",
    )
)
```

Avoid generic top-level shared keys such as `"invoices"`, `"notifications"`, or
framework-populated / fallback keys (`auth`, `menus`, `menuGroups`, `i18n`,
`csrfToken`, `nativePrefixes`, `homeUrl`, `branding`): ordinary shared-props
providers cannot overwrite keys already populated by built-ins or earlier
providers (and hosting fills `homeUrl` and `branding` defaults after providers
if unset), while any view endpoint returning `inertia.render(..., {"invoices": ...})`
merges its page-level props over shared props on the same top-level key,
overwriting the shared badge object on that page.

When the resolved shared prop is a positive integer, the sidebar renders a
compact count pill beside the item label (capped at `99+` for values above 99).
Each path segment must be an own property of a non-array object (array indices
and inherited prototype keys are ignored). Zero, negative, non-integer, or
missing values render no badge. `badge_prop` works on top-level and nested child
entries alike, and hosts can set or clear it through
`registry.override(..., badge_prop=...)` (pass `""` to clear).

## Collapsing

Group headers collapse and expand their group. The state is kept per browser in
`localStorage` (`sm.nav.collapsed.<section>`); groups start expanded, and the
group holding the current page is always open.

## Host overrides

An app can rearrange another module's entries without forking it. Call
`override` on the registry after building the app (or inside `customize`):

```python
registry = app.state.sm.menu_registry

registry.override("newsletter.import", hidden=True)
registry.override("events.calendar", group="content", order=5)
registry.override(lambda item: item.url.startswith("/analytics"), label="Reports")
registry.override_group("engagement", label="Marketing", order=150)
```

Overrides apply to static and provider items alike, in the order they were
registered, before permission filtering. An override whose key never matches
logs one warning.

A `label` override replaces the original translation as well; pass `label_key`
alongside it to translate the new label. This also applies to `override_group`.
Changing `group` clears the item's old `group_key`; registered groups use their
own catalog key.

## Payload

`menus[section]` is the list of top-level entries, ordered for display:

```text
{label, url, icon, method, group, key, groupKey, badgeProp?, children: [...]}
```

`group` is the translated group label and `groupKey` its stable key (empty when
ungrouped). `badgeProp` is included only when `badge_prop` is set.
`menuGroups[section]` lists `{key, label, icon, order}` for groups
with at least one visible entry. See [Shared props](/frontend/shared-props).

## Diagnostics

`SM037` (dev boot and the Doctor screen) flags an entry whose URL is served by a
module's `AdminSurface` (so it renders in `AdminLayout`) but is registered
outside the admin sidebar, an admin-sidebar entry outside `/admin/`, a group that resolves to an ad-hoc group, a `parent`
that names a missing key or a child, and duplicate keys. See
[Diagnostic codes](/reference/diagnostic-codes).
