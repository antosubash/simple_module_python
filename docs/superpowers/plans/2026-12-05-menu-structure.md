# Menu structure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Registered menu groups, one level of nesting, collapsible groups, host overrides and an `SM037` doctor check, in the framework, with this repo's own modules migrated.

**Architecture:** All grouping/nesting/override logic lives in `MenuRegistry` (`framework/core/simple_module_core/web/menu.py`) and is applied server-side in `get_for_user`, so the payload arrives ordered, grouped and nested. The layout middleware adds a `menuGroups` shared prop. The React sidebar renders groups as collapsible sections and children under their parent; `<ModuleTabs/>` reuses the same data.

**Tech Stack:** Python 3.12, FastAPI, pytest; React + Inertia v3, Vitest, Tailwind 4.

**Spec:** `docs/superpowers/specs/2026-12-05-menu-structure-design.md`

## Global Constraints

- Canonical groups (exact): sidebar `content`/Content/200, `engagement`/Engagement/300, `organisation`/Organisation/400; adminSidebar `access`/Access/100, `appearance`/Appearance/200, `data`/Data/300, `system`/System/900. Label keys `ui.nav_groups.<key>`.
- Legacy `group="System"` etc. must resolve to the canonical group (case-insensitive key or English label); unresolved strings stay ad-hoc groups, ordered after registered groups.
- `order` is local to the group. Ungrouped items render first, headerless.
- One level of nesting only. Permission rule unchanged: never show an entry that 403s.
- localStorage key: `sm.nav.collapsed.<section>` (JSON array of collapsed group keys).
- Diagnostic code: `SM037`, WARNING.
- New locale keys: run `make gen-i18n` and commit generated files. No `as unknown as`. Untranslated-string gate applies to new `.tsx` literals.
- Machine load: `~/.agents/bin/wait-for-headroom` before any full suite; `PYTEST_WORKERS=8`; targeted tests while iterating.

## Review Focus

1. Provider items (pagebuilder, records) that name a static parent, or are themselves parents → nesting must work across static + provider items (test in Task 1).
2. A parent the user may not open but whose child they may → container row pointing at first visible child (Task 1).
3. Overlapping URLs (`/admin/newsletter/` vs `/admin/newsletter/segments`) → longest-prefix active item (Task 4).
4. Corrupt/absent localStorage value → all groups expanded, no crash (Task 4).
5. Override targeting a key that never appears → one warning, no exception, no per-request log spam (Task 1).

---

### Task 1: Registry — groups, resolution, nesting, overrides

**Files:**
- Modify: `framework/core/simple_module_core/web/menu.py` (split helpers into `framework/core/simple_module_core/web/_menu_tree.py` if the file passes the size cap)
- Modify: `framework/core/simple_module_core/web/admin_surface.py` (no API change; group resolution now happens in the registry)
- Test: `framework/core/tests/web/test_menu.py`, new `framework/core/tests/web/test_menu_groups.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class MenuGroup(key: str, label: str, label_key: str = "", order: int = 0, section: MenuSection = MenuSection.SIDEBAR, icon: str = "")`
  - `CANONICAL_GROUPS: tuple[MenuGroup, ...]` (values from Global Constraints), registered by `MenuRegistry.__init__`.
  - `MenuItem` new fields `key: str = ""`, `parent: str = ""`.
  - `MenuRegistry.add_group(group: MenuGroup) -> None` (ValueError on duplicate `(section, key)`)
  - `MenuRegistry.override_group(key: str, *, section: MenuSection = MenuSection.SIDEBAR, label: str | None = None, label_key: str | None = None, order: int | None = None, icon: str | None = None) -> None` (KeyError if unknown)
  - `MenuRegistry.override(target: str | Callable[[MenuItem], bool], *, hidden: bool = False, group: str | None = None, order: int | None = None, label: str | None = None, label_key: str | None = None, parent: str | None = None, section: MenuSection | None = None, icon: str | None = None) -> None`
  - `MenuRegistry.groups(section: MenuSection) -> list[MenuGroup]` (registered, sorted by order)
  - `MenuRegistry.resolve_group(item: MenuItem) -> MenuGroup | None` (None = ungrouped; ad-hoc groups returned as synthetic `MenuGroup(key="adhoc:<label>", label=<group>, label_key=<group_key>, order=10_000 + lowest item order)`)
  - `get_for_user(...)` item dicts gain `"key"`, `"groupKey"` (resolved group key, `""` if ungrouped), `"children": list[dict]` (children dicts have label/url/icon/method/key/groupKey and `children: []`). Top-level lists are sorted by `(group order, item order, label)`; ungrouped first.
  - `MenuRegistry.visible_groups(menus: dict[str, list[dict]], translate: Callable[[str], str] | None = None) -> dict[str, list[dict]]` → per section `[{"key","label","icon","order"}]` for groups with ≥1 top-level item, display order.

- [ ] **Step 1: Write failing tests** in `test_menu_groups.py`:
  - `test_canonical_groups_registered` — `[g.key for g in MenuRegistry().groups(MenuSection.ADMIN_SIDEBAR)] == ["access","appearance","data","system"]`.
  - `test_legacy_label_resolves_to_canonical` — item `group="System"` in adminSidebar → payload `groupKey == "system"`; and only one group in `visible_groups`.
  - `test_order_is_group_local` — content item order 999 sorts before engagement item order 1.
  - `test_ungrouped_first` — ungrouped order 500 precedes `access` item order 0.
  - `test_adhoc_group_after_registered` — `group="Widgets"` lands after `system`, label "Widgets", key startswith `"adhoc:"`.
  - `test_children_nested_under_parent` — parent `key="nl.campaigns"`, child `parent="nl.campaigns"` → child absent from top level, present in parent's `children`, child inherits parent's groupKey.
  - `test_parent_hidden_but_child_visible_becomes_container` — parent `permissions=["x"]`, child no perms, user lacks `x` → parent row present with `url == child.url`.
  - `test_missing_parent_renders_top_level`; `test_grandchild_treated_as_top_level`.
  - `test_provider_child_nests_under_static_parent` (via `get_for_request` with an `add_provider`).
  - `test_override_hidden`, `test_override_moves_group_and_order`, `test_override_predicate`, `test_override_applies_to_provider_items`.
  - `test_override_unknown_key_warns_once(caplog)` — two `get_for_user` calls → exactly one warning record.
  - `test_add_group_duplicate_raises`; `test_override_group_reorders`.
  - `test_admin_surface_group_resolves` — `AdminSurface(prefix="/admin/x", menu_group="Access")` item → `groupKey == "access"`.
- [ ] **Step 2:** `uv run pytest framework/core/tests/web/test_menu_groups.py -q` → FAIL (ImportError `MenuGroup`).
- [ ] **Step 3:** Implement. Overrides are applied in `get_for_user` before filtering (via `dataclasses.replace`; `hidden` drops the item). Nesting after filtering. Keep `get_for_request` signature.
- [ ] **Step 4:** `uv run pytest framework/core/tests/web -q` → PASS; update any old `test_menu.py` assertions that relied on global order/flat children only where the spec changed behaviour.
- [ ] **Step 5:** Commit `feat(core): menu groups, nesting and overrides`.

### Task 2: Payload, `SM037`, framework modules

**Files:**
- Modify: `framework/hosting/simple_module_hosting/pipeline/middleware.py:140` (add `"menuGroups": self.menu_registry.visible_groups(menus, translate)`)
- Create: `framework/hosting/simple_module_hosting/boot/_menu_checks.py` (`check_menu_structure(registry: MenuRegistry) -> list[Diagnostic]`)
- Modify: `framework/hosting/simple_module_hosting/boot/_boot_checks.py`, `boot/app_builder.py:295` (`report_menu_structure(app, diagnostics_state)` next to SM031); Doctor screen gets it through the same diagnostics state.
- Modify: menu registrations in `modules/{api_tokens,audit_log,background_tasks,branding,dashboard,feature_flags,file_storage,permissions,settings,sharing,tenants,users}/**/module.py` — add `key="<module>.<entry>"`, canonical group keys, Logs `parent="background_tasks.tasks"`, per spec §8; `AdminSurface.menu_group` → keys.
- Modify: `framework/hosting/simple_module_hosting/ui_locales/{en,de,es}.json` (add `ui.nav_groups.{content,engagement,organisation,access,appearance,data,system}` where missing), then `make gen-i18n`.
- Test: `framework/hosting/tests/boot/test_menu_checks.py`, `framework/hosting/tests/frontend/test_menu_providers_wiring.py` (menuGroups present), existing module menu tests.

**Interfaces:**
- Consumes: Task 1 API.
- Produces: shared prop `menuGroups: Record<section, {key,label,icon,order}[]>`; `SM037` diagnostics.

- [ ] **Step 1: Failing tests** in `test_menu_checks.py`, each asserting `code == "SM037"` and a message substring:
  - admin URL in sidebar (`"/admin/"` + `"adminSidebar"`), adminSidebar item outside `/admin/`, ad-hoc group (`"unknown group"`), missing parent (`"parent"`), duplicate key (`"duplicate key"`), clean registry → `[]`.
  - In `test_menu_providers_wiring.py`: an Inertia response's shared props contain `menuGroups["adminSidebar"]` with `access` first.
  - `test_framework_menu_is_sm037_clean` — build the host app (existing app fixture) and assert `check_menu_structure(app.state.sm.menu_registry) == []`.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3:** Implement check + wiring + module migrations + locale keys; `make gen-i18n`.
- [ ] **Step 4:** `uv run pytest framework/hosting/tests modules/branding/tests modules/feature_flags/tests modules/file_storage/tests -q` → PASS.
- [ ] **Step 5:** Commit `feat(hosting): menuGroups prop, SM037, canonical groups for framework modules`.

### Task 3: Frontend types + collapsible grouped sidebar

**Files:**
- Modify: `packages/ui/src/types.ts` (`MenuItem` gains `key?: string; groupKey?: string; children?: MenuItem[]`; new `export interface MenuGroupInfo { key: string; label: string; icon: string; order: number }`; shared props gain `menuGroups?: Partial<Record<'sidebar'|'adminSidebar'|'navbar'|'userDropdown', MenuGroupInfo[]>>`)
- Modify: `packages/ui/src/layouts/SidebarNav.tsx`, `SidebarLayout.tsx` (pass groups), new `packages/ui/src/layouts/useCollapsedGroups.ts`
- Modify: `packages/ui/src/index.ts` exports
- Test: `packages/ui/src/layouts/SidebarNav.test.tsx` (new)

**Interfaces:**
- Produces: `useCollapsedGroups(section: string): { isCollapsed(key: string): boolean; toggle(key: string): void }`; `flattenMenu(items: MenuItem[]): MenuItem[]` in `packages/ui/src/lib/menu.ts`; `findActiveItem(items: MenuItem[], url: string): MenuItem | null` (longest-prefix over flattened items, using `isUnder`).

- [ ] **Step 1: Failing Vitest tests:** headers render from `menuGroups` in given order; clicking a header (`role=button`, `aria-expanded`) hides its rows and writes `sm.nav.collapsed.sidebar`; reload with stored value keeps it collapsed; group of active item stays open even if stored collapsed; garbage localStorage (`"{"`) → all expanded; ungrouped items have no header; items whose group key is missing from `menuGroups` still render (header = `item.group`).
- [ ] **Step 2:** `npx vitest run packages/ui/src/layouts/SidebarNav.test.tsx` → FAIL.
- [ ] **Step 3:** Implement. Header label is translated server-side already; any new literal (chevron aria-label) goes through `t(keys.ui.nav.*)` with keys added to the ui catalog + `make gen-i18n`.
- [ ] **Step 4:** tests PASS; `npx tsc -p packages/ui --noEmit` clean.
- [ ] **Step 5:** Commit `feat(ui): collapsible menu groups`.

### Task 4: Children, active item, ModuleTabs, palette

**Files:**
- Modify: `packages/ui/src/layouts/SidebarNav.tsx`, `SidebarLayout.tsx` (replace `activeSection` lookup with `findActiveItem` over flattened items), `components/CommandPalette.tsx`, `layouts/AdminSectionLink.tsx`, `components/ErrorShell.tsx`, `components/AppTopbar.tsx` (flatten where they search items)
- Create: `packages/ui/src/components/ModuleTabs.tsx`; export from `packages/ui/src/index.ts`
- Test: `packages/ui/src/lib/menu.test.ts`, `packages/ui/src/components/ModuleTabs.test.tsx`, extend `SidebarNav.test.tsx`, existing `CommandPalette` tests

**Interfaces:**
- Consumes: Task 3 `flattenMenu`, `findActiveItem`.
- Produces: `export function ModuleTabs(props: { section?: 'sidebar' | 'adminSidebar' }): JSX.Element | null`.

- [ ] **Step 1: Failing tests:**
  - `findActiveItem` picks `/admin/newsletter/segments` over `/admin/newsletter/` for URL `/admin/newsletter/segments/3`.
  - SidebarNav: children hidden when neither parent nor child active; shown when a child is active; chevron button toggles them (`aria-expanded`).
  - ModuleTabs: on a child URL renders parent + children as tabs with the active one selected; on an unrelated URL renders nothing.
  - CommandPalette lists child entries.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement with the existing `components/ui/tabs.tsx` primitive and `Link`.
- [ ] **Step 4:** `npx vitest run packages/ui` → PASS; `make ci-js-typecheck` clean.
- [ ] **Step 5:** Commit `feat(ui): nested menu items and ModuleTabs`.

### Task 5: Docs, scaffold, skills, changelog

**Files:**
- Modify: `docs/framework/lifecycle.md` (`register_menu_items` section), `docs/framework/permissions.md` (menu section), create `docs/framework/menus.md` (groups table, resolution rules, nesting, overrides, ModuleTabs, collapse) + sidebar entry in `docs/.vitepress/config.ts`, `docs/reference/diagnostic-codes.md` (`SM037` row), `docs/frontend/shared-props.md` (`menuGroups`)
- Modify: `framework/cli/simple_module_cli/templates/module/**/module.py.tpl` (emit `key="__PACKAGE__.list"` and a canonical group), template test if it asserts content
- Modify: `skills/simple-module-registries/SKILL.md`, `skills/simple-module-creating/SKILL.md`, `skills/simple-module-doctor/SKILL.md`
- Modify: `CHANGELOG.md` `[Unreleased]`: Added (groups, nesting, overrides, ModuleTabs, collapsible sidebar, SM037); Changed — **behaviour change**: `order` is group-local, legacy group labels map onto canonical groups.

- [ ] **Step 1:** Write docs; `uv run ruff format docs/`.
- [ ] **Step 2:** `make lint` → PASS (doc paths, format, i18n freshness, untranslated, file-size).
- [ ] **Step 3:** `uv run pytest framework/cli/tests -q -k scaffold` → PASS.
- [ ] **Step 4:** Commit `docs: menu structure guide, SM037, scaffold and skills`.
