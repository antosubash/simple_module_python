import { Link, usePage } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { ChevronDown } from 'lucide-react';
import { type ReactNode, useId, useState } from 'react';
import { NavIcon } from '../components/NavIcon';
import { flattenMenu, formatBadgeCount, resolveMenuBadgeCount } from '../lib/menu';
import { isPostMenuItem, type MenuGroupInfo, type MenuItem } from '../types';
import { AdminSectionLink } from './AdminSectionLink';
import type { SidebarTheme } from './sidebar-theme';
import { useCollapsedGroups } from './useCollapsedGroups';

// Phones get 44px rows; the desktop sidebar keeps the deck's tighter 40px.
const NAV_ROW =
  'flex items-center gap-3 min-h-11 lg:min-h-0 pointer-coarse:min-h-11 px-3 py-2.5 rounded-lg text-[15px] font-medium transition-all duration-150';

function groupMenuItems(items: MenuItem[], metadata?: MenuGroupInfo[]) {
  const groups = new Map<string, { key: string; label: string; icon: string; items: MenuItem[] }>();
  groups.set('', { key: '', label: '', icon: '', items: [] });
  for (const group of metadata ?? []) groups.set(group.key, { ...group, items: [] });
  for (const item of items) {
    const key = metadata
      ? (item.groupKey ??
        metadata.find((group) => group.label === item.group)?.key ??
        item.group ??
        '')
      : (item.group ?? '');
    let group = groups.get(key);
    if (!group) {
      group = { key, label: item.group ?? '', icon: '', items: [] };
      groups.set(key, group);
    }
    group.items.push(item);
  }
  return [...groups.values()].filter((group) => group.items.length > 0);
}

interface NavItemProps {
  item: MenuItem;
  active: MenuItem | null | undefined;
  theme: SidebarTheme;
  pageProps: Record<string, unknown>;
  onNavigate: () => void;
}

function NavItem({ item, active, theme, pageProps, onNavigate }: NavItemProps) {
  const { t } = useT();
  const [expanded, setExpanded] = useState(false);
  const childrenId = useId();
  const children = item.children ?? [];
  const isActive = item === active;
  const pinnedOpen = isActive || children.some((child) => child === active);
  const open = expanded || pinnedOpen;
  const link = (entry: MenuItem, nested = false) => {
    const isEntryActive = entry === active;
    const badgeCount = resolveMenuBadgeCount(pageProps, entry.badgeProp);
    return (
      <Link
        key={entry.key || entry.url}
        href={entry.url}
        method={isPostMenuItem(entry) ? 'post' : 'get'}
        as={isPostMenuItem(entry) ? 'button' : 'a'}
        onClick={onNavigate}
        aria-current={isEntryActive ? 'page' : undefined}
        className={`${NAV_ROW} flex-1 min-w-0 ${nested ? 'pl-9' : ''} ${isEntryActive ? theme.activeClass : theme.inactiveClass}`}
      >
        {/* The phone drawer is a list of names; icons crowd its narrow rows. */}
        <NavIcon name={entry.icon} className="hidden lg:block w-5 h-5 shrink-0" />
        <span className="truncate">{entry.label}</span>
        {badgeCount !== null && (
          <span
            data-slot="menu-badge"
            className={`ml-auto inline-flex min-w-5 shrink-0 items-center justify-center rounded-full px-1.5 py-0.5 text-[11px] font-semibold leading-none tabular-nums ${
              isEntryActive
                ? 'bg-primary-foreground/20 text-primary-foreground'
                : 'bg-primary text-primary-foreground'
            }`}
          >
            {formatBadgeCount(badgeCount)}
          </span>
        )}
      </Link>
    );
  };
  return (
    <div>
      <div className="flex items-center gap-0.5">
        {link(item)}
        {children.length > 0 && (
          <button
            type="button"
            disabled={pinnedOpen}
            aria-expanded={open}
            aria-controls={childrenId}
            aria-label={t(open ? keys.ui.nav.collapse_children : keys.ui.nav.expand_children, {
              label: item.label,
            })}
            onClick={() => setExpanded(!open)}
            className={`flex size-11 lg:size-8 pointer-coarse:size-11 shrink-0 items-center justify-center rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${theme.inactiveClass}`}
          >
            <ChevronDown
              aria-hidden="true"
              className={`size-4 transition-transform ${open ? '' : '-rotate-90'}`}
            />
          </button>
        )}
      </div>
      {children.length > 0 && (
        <div id={childrenId} hidden={!open} className="space-y-0.5">
          {children.map((child) => link(child, true))}
        </div>
      )}
    </div>
  );
}

interface SidebarNavProps {
  menuItems: MenuItem[];
  groups?: MenuGroupInfo[];
  section?: 'sidebar' | 'adminSidebar';
  adminItems: MenuItem[];
  active: MenuItem | null | undefined;
  theme: SidebarTheme;
  /** The app sidebar ends with a link into the admin section; the admin one does not. */
  showAdminLink: boolean;
  onNavigate: () => void;
  /** Rendered after the last group, inside the scroll area. */
  children?: ReactNode;
}

/** The sidebar's grouped navigation list. */
export function SidebarNav({
  menuItems,
  groups,
  section = 'sidebar',
  adminItems,
  active,
  theme,
  showAdminLink,
  onNavigate,
  children,
}: SidebarNavProps) {
  const { t } = useT();
  const pageProps = usePage().props;
  const { isCollapsed, toggle } = useCollapsedGroups(section);
  return (
    <nav aria-label={t(keys.ui.nav.sidebar)} className="min-h-0 flex-1 px-3 py-4 overflow-y-auto">
      {groupMenuItems(menuItems, groups).map((group, groupIndex) => {
        const pinnedOpen = flattenMenu(group.items).some((item) => item === active);
        const collapsed = Boolean(group.key) && isCollapsed(group.key) && !pinnedOpen;
        return (
          <div key={group.key} className={groupIndex === 0 ? 'space-y-0.5' : 'mt-4 space-y-0.5'}>
            {group.key && (
              <button
                type="button"
                disabled={pinnedOpen}
                aria-expanded={!collapsed}
                onClick={() => toggle(group.key)}
                className={`flex w-full items-center gap-2 min-h-11 lg:min-h-0 pointer-coarse:min-h-11 px-3 pb-1.5 text-left text-[11px] max-lg:text-xs font-bold uppercase tracking-[0.09em] rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${theme.mutedTextClass}`}
              >
                {group.icon && <NavIcon name={group.icon} className="hidden lg:block size-3.5" />}
                {group.label}
                <ChevronDown
                  aria-hidden="true"
                  className={`ml-auto size-3.5 transition-transform ${collapsed ? '-rotate-90' : ''}`}
                />
              </button>
            )}
            {!collapsed &&
              group.items.map((item) => (
                <NavItem
                  key={item.key || item.url}
                  item={item}
                  active={active}
                  theme={theme}
                  pageProps={pageProps}
                  onNavigate={onNavigate}
                />
              ))}
          </div>
        );
      })}
      {showAdminLink && (
        <AdminSectionLink
          adminItems={adminItems}
          className={`min-h-11 lg:min-h-0 pointer-coarse:min-h-11 ${theme.inactiveClass}`}
          onNavigate={onNavigate}
        />
      )}
      {children}
    </nav>
  );
}
