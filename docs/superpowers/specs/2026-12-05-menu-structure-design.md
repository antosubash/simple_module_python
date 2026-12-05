# Menu structure: groups, nesting, collapsing and host overrides

Status: approved 2026-12-05. Framework half lands in `simple_module_python`; the
module migration lands in `smpy_modules` after the next framework release.

## Why

The `smpy_modules` host registers 45 static menu items plus per-request ones
(pagebuilder's Site entries, one entry per record type). An admin sees about 30
flat rows in the app sidebar and about 20 in the admin sidebar. The causes are
structural:

1. **One global `order` namespace.** A group's position is the position of its
   lowest-ordered item, so modules compete for numbers. Collisions exist today
   (390, 15, 105), and an `Access` group starting at `0` absorbs Billing at `95`.
2. **Groups are free text.** `System` appears in both sidebars, the app sidebar
   has an `Administration` group, and pagebuilder translates its group under its
   own namespace instead of the shared `ui` namespace.
3. **Admin screens leak into the app sidebar** (`/admin/search`,
   `/admin/workflows`, `/admin/news/*`, …), against the rule in
   `docs/framework/lifecycle.md` that URL, menu section and layout move together.
4. **No hierarchy.** Every secondary screen (Trash, Suppressions, Import,
   Settings, Reminders, …) is a full sidebar row; groups cannot collapse.
5. **A host cannot adjust** another module's entries without forking it.

## Goals

- Groups are first-class, registered once, with their own order and a shared
  translated label. Item `order` is local to its group.
- One level of nesting: a module shows one sidebar row with its secondary
  screens underneath.
- Collapsible groups that remember their state.
- A host-level override API to hide, move, rename, regroup and reorder entries.
- Doctor catches the drift that caused this (admin URL outside the admin
  section, unknown group, broken parent links).

## Non-goals

- Per-user menu customisation (drag to reorder, pinning).
- A DB-backed menu editor.
- A two-level "area rail + contextual sidebar" layout (option C below). Worth
  revisiting past ~100 entries.
- Changing `navbar` or `userDropdown` behaviour beyond carrying the new fields.

## Anti-goals

- Breaking third-party modules that set `group="Some Label"` today. They must
  keep rendering, grouped as before.
- An entry that 403s on click (the existing permission rule stays).
- Two headers for one group (e.g. a legacy `"System"` label next to the
  canonical `system` group).

## Approaches considered

- **A. Re-taxonomy only.** Rename groups and renumber orders in each module.
  Cheap, but still ~30 rows, and nothing stops drift. Rejected.
- **B. Framework structure (chosen).** Registered groups, nesting, collapsing,
  overrides, doctor checks. Fixes the causes for every app.
- **C. Area rail + contextual sidebar.** Best at 100+ entries; changes the look
  of every app. Deferred.

## Design

### 1. `MenuGroup` and the canonical set

`simple_module_core.web.menu`:

```python
@dataclass(frozen=True)
class MenuGroup:
    key: str  # stable id, e.g. "content"
    label: str  # English fallback
    label_key: str = ""  # catalog key, "ui.nav_groups.<key>" for canonical groups
    order: int = 0
    section: MenuSection = MenuSection.SIDEBAR
    icon: str = ""
```

`MenuRegistry` gains `add_group(group)` (raises on a duplicate `(section, key)`)
and `override_group(key, *, section=..., label=..., label_key=..., order=...,
icon=...)`. The framework registers the canonical groups itself when the
registry is created, so every app has them:

| Section | key | Label | order |
|---|---|---|---|
| sidebar | `content` | Content | 200 |
| sidebar | `engagement` | Engagement | 300 |
| sidebar | `organisation` | Organisation | 400 |
| adminSidebar | `access` | Access | 100 |
| adminSidebar | `appearance` | Appearance | 200 |
| adminSidebar | `data` | Data | 300 |
| adminSidebar | `system` | System | 900 |

Labels live in `ui.nav_groups.*` (the namespace already used by
`ui.nav_groups.access`). Modules may register their own groups with
`add_group`; their label key should still be in their own catalog.

Ungrouped items render first, headerless, ordered by `order` (Dashboard,
Assistant, Analytics). This replaces the "Home" group floated during design: a
header over three top-level links adds nothing.

### 2. Resolving `MenuItem.group`

`MenuItem.group` keeps its type (`str`). Resolution per item, per section:

1. Exact match on a registered group key in the item's section → that group.
2. Otherwise a case-insensitive match on a registered group's key or English
   `label` in that section → that group (so legacy `"System"`, `"Access"`,
   `"Content"` land in the canonical group, no duplicate header).
3. Otherwise an **ad-hoc group** labelled with the string (current behaviour),
   using `group_key` for translation, ordered after all registered groups of the
   section by its lowest item order. Doctor warns (§6).

Items sort by `(group order, item order, label)`; `order` is now local to the
group. `AdminSurface.menu_group` resolves the same way.

### 3. Nesting

`MenuItem` gains:

- `key: str = ""` — stable id. Needed to be a parent or an override target.
  Convention: `<module>.<entry>` (e.g. `newsletter.campaigns`).
- `parent: str = ""` — key of the parent item. One level only.

Rules, applied after permission/role/auth filtering:

- A child takes its parent's section and group; its own `group` is ignored.
- A parent is shown if it passes its own filter **or** any child is visible.
  If it fails its own filter, it renders as a container whose `url` is the first
  visible child's URL.
- A child whose parent key is missing (not registered, or a provider item not
  emitted this request) renders as a top-level item in its own group. Doctor
  warns for static items.
- A child that names a child as parent is treated as a top-level item (doctor
  warns).

### 4. Payload

`menus[section]` stays a list of top-level items (so `navbar`/`userDropdown`
consumers are untouched). Each item dict gains:

```text
key, groupKey, children: [ {label, url, icon, method, key} ... ]
```

`group` stays the translated display label. A new shared prop
`menuGroups[section]` lists `{key, label, icon, order}` for groups that have at
least one visible item, in display order. TS types in `packages/ui/src/types.ts`
gain `key?`, `groupKey?`, `children?` and a `MenuGroup` type.

### 5. Host overrides

```python
registry.override(
    "newsletter.import",  # key, or a predicate Callable[[MenuItem], bool]
    hidden=True,  # or any of: group=, order=, label=, label_key=,
    # parent=, section=, icon=
)
```

Overrides are stored and applied in `get_for_user` to static **and** provider
items, in registration order, before filtering and grouping. A key override that
matches nothing logs one warning at first use (not per request). Hosts call it
on `app.state.sm.menu_registry` after `build_host_app`, or in `customize`.

### 6. Doctor: `SM037` (WARNING)

A dev-boot check over the static registry (like `SM031`, also in the Doctor
screen; in `make doctor` too if that path has the registry). One code, distinct
messages:

- URL covered by a module's `AdminSurface` prefix (so the page renders in
  `AdminLayout`) registered outside `adminSidebar`, or an `adminSidebar` item
  whose URL is not under `/admin/`. (Plain `/admin/*` URLs that render in the
  app layout, like news/newsletter/events today, are not flagged: the layout,
  not the URL, decides which sidebar the user sees.)
- `group` that resolves to an ad-hoc group (§2 step 3).
- `parent` naming a missing key, a child as parent, or a duplicate `key`.

Documented in `docs/reference/diagnostic-codes.md`.

### 7. UI (`@simple-module-py/ui`)

- **SidebarNav:** render groups from `menuGroups`, headers are buttons that
  collapse/expand. State persisted in `localStorage` under
  `sm.nav.collapsed.<section>` (a list of collapsed keys); groups start expanded;
  the group holding the active item is always open. Ungrouped items have no
  header and do not collapse.
- **Children:** a parent row with children shows a disclosure chevron. Children
  render indented under it when the active item is the parent or one of its
  children, or when the user expanded it (expansion not persisted). Active-item
  detection (`activeSection`) must consider children; the longest matching URL
  prefix wins, so `/admin/newsletter/segments` activates Segments, not Campaigns.
- **`<ModuleTabs />`:** new exported component. Finds the parent whose subtree
  holds the active URL and renders the parent plus its children as tabs (the
  existing tabs primitive). Renders nothing when there is no such parent.
- **CommandPalette:** flattens children; heading is the group label.
- **AdminSectionLink**, **ErrorShell**, **AppTopbar**: keep working with the
  nested shape (flatten where they search items).
- Keyboard and a11y: group headers are `<button aria-expanded>`; the chevron is
  a separate button with an accessible label; mobile drawer keeps 44px rows.

### 8. Framework modules in this repo

Move to keys and canonical groups (labels unchanged):

- sidebar: Dashboard (ungrouped), Files → `content`; Organisations, Members,
  Organisation settings → `organisation`.
- adminSidebar: Users, Permissions, Sharing, API tokens, Tenants → `access`;
  Branding → `appearance`; Settings, Feature flags, Background tasks (Logs as
  its child), Audit log, Doctor → `system`.
- `AdminSurface.menu_group` values become keys.

### 9. Docs, scaffold, skills, changelog

- `docs/framework/lifecycle.md` (`register_menu_items`), `permissions.md`
  (menu section), a new "Menus" section or page covering groups, nesting,
  overrides; `docs/reference/diagnostic-codes.md` (`SM037`).
- Module scaffold template (`framework/cli/simple_module_cli/templates/module/`)
  emits `key=` and a canonical group.
- Shipped skills under `skills/` that teach menu registration.
- `CHANGELOG.md` `[Unreleased]`: new API, group resolution change (behaviour
  change: `order` is now group-local), `SM037`.

### 10. `smpy_modules` migration (separate PR, after release)

App sidebar (admin view): ungrouped Dashboard, Assistant, Analytics;
`content`: News (Articles ▸ Categories, Trash), Site (Pages ▸ Site layout, Media
library, Import / Export), Files; `engagement`: Newsletter (Campaigns ▸
Segments, Subscribers, Suppressions, Import, Settings), Events (Calendar ▸
Events, Calendars, Reminders, Event categories, Import events);
`organisation`: Organisations, Members, Organisation settings, Billing.

Admin sidebar: `access` adds platform Billing; `data`: Record types (+ per-type
entries as children), Image collections; `system` adds Workflows, Search index,
AI. AI moves `/ai/*` → `/admin/ai/*` with `AdminLayout` and a redirect from the
old prefix. "My registrations" moves to the app sidebar if its route is
personal rather than administrative (builder checks the route's gate). Module
pages adopt `<ModuleTabs />` where they have their own tab bar.

## Left to the builder

- Exact chevron/indent styling (follow the existing deck look).
- Whether `override` predicates also accept a URL string (a key is enough).
- How `make doctor` gets a registry for `SM037` (dev boot is required; doctor is
  nice to have).
