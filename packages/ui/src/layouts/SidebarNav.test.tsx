import { configureI18n } from '@simple-module-py/i18n';
import { act, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import { StrictMode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { MenuItem } from '../types';

let PAGE_PROPS: Record<string, unknown> = {};
vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: PAGE_PROPS }),
  Link: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock('./AdminSectionLink', () => ({ AdminSectionLink: () => <a href="/admin">admin</a> }));

import { SidebarNav } from './SidebarNav';
import { DEFAULT_SIDEBAR_THEME } from './sidebar-theme';
import { useCollapsedGroups } from './useCollapsedGroups';

const theme = { ...DEFAULT_SIDEBAR_THEME, mobileTitleLabel: 'App' };
const items: MenuItem[] = [
  { label: 'Home', url: '/', icon: 'home' },
  { label: 'Users', url: '/users/', icon: 'users', group: 'Access' },
  { label: 'Roles', url: '/roles/', icon: 'users', group: 'Access' },
];

beforeEach(() => {
  PAGE_PROPS = {};
  localStorage.clear();
  configureI18n({
    locale: 'en',
    messages: {
      'ui.nav.expand_children': 'Expand {label}',
      'ui.nav.collapse_children': 'Collapse {label}',
    },
  });
});

const renderNav = (props: Partial<React.ComponentProps<typeof SidebarNav>> = {}) =>
  render(
    <SidebarNav
      menuItems={items}
      adminItems={[]}
      active={items[1]}
      theme={theme}
      showAdminLink={false}
      onNavigate={() => {}}
      {...props}
    />,
  );

describe('SidebarNav and useCollapsedGroups', () => {
  test('renders groups, active highlight, admin link, footer slot, and ordered collapse persistence', () => {
    const { rerender, unmount } = renderNav();
    expect(screen.getAllByText('Access')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Users' }).className).toContain(theme.activeClass);
    expect(screen.getByRole('link', { name: 'Roles' }).className).not.toContain(theme.activeClass);
    expect(screen.queryByRole('link', { name: 'admin' })).toBeNull();
    for (const item of items)
      expect(screen.getByRole('link', { name: item.label })).not.toHaveAttribute('data-state');

    rerender(
      <SidebarNav
        menuItems={items}
        adminItems={[]}
        active={null}
        theme={theme}
        showAdminLink
        onNavigate={() => {}}
      >
        <span>slot</span>
      </SidebarNav>,
    );
    expect([screen.getByRole('link', { name: 'admin' }), screen.getByText('slot')]).toHaveLength(2);
    unmount();

    const grouped: MenuItem[] = [
      { label: 'Home', url: '/', icon: 'home', groupKey: '' },
      { label: 'Users', url: '/users/', icon: 'users', group: 'Old', groupKey: 'access' },
      { label: 'Files', url: '/files/', icon: 'file', group: 'Old', groupKey: 'content' },
    ];
    const groups = [
      { key: 'content', label: 'Content', icon: 'file', order: 200 },
      { key: 'access', label: 'Access', icon: 'users', order: 100 },
    ];
    const v2 = renderNav({ menuItems: grouped, groups, active: null });
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Content', 'Access']);
    fireEvent.click(screen.getByRole('button', { name: 'Access' }));
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull();
    expect(JSON.parse(localStorage.getItem('sm.nav.collapsed.sidebar') ?? 'null')).toEqual([
      'access',
    ]);
    v2.unmount();

    renderNav({ menuItems: grouped, groups, active: grouped[1] });
    expect(screen.getByRole('button', { name: 'Access' })).toBeDisabled();
    expect(screen.getByRole('link', { name: 'Users' })).toBeVisible();

    localStorage.setItem('sm.nav.collapsed.sidebar', '{bad');
    renderNav({ menuItems: grouped, groups, active: null });
    expect(screen.getAllByRole('button', { name: 'Access' })[1]).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  test('toggles nested children, expands active subtree, renders badges, and persists useCollapsedGroups', () => {
    PAGE_PROPS = {
      unread: 5,
      notifications: { unreadCount: 120 },
      zero: 0,
      alerts: { pending: 4 },
    };
    const child: MenuItem = {
      key: 'inbox.alerts',
      label: 'Alerts',
      url: '/inbox/alerts',
      icon: 'bell',
      badgeProp: 'alerts.pending',
    };
    const parent: MenuItem = {
      key: 'inbox',
      label: 'Inbox',
      url: '/inbox',
      icon: 'mail',
      group: 'Eng',
      groupKey: 'eng',
      badgeProp: 'unread',
      children: [child],
    };
    const onNavigate = vi.fn();
    const { unmount } = renderNav({
      menuItems: [
        parent,
        { label: 'Updates', url: '/a', icon: 'bell', badgeProp: 'notifications.unreadCount' },
        { label: 'Zero', url: '/z', icon: 'home', badgeProp: 'zero' },
      ],
      active: null,
      onNavigate,
    });
    expect(screen.queryByRole('link', { name: 'Alerts' })).toBeNull();
    expect(within(screen.getByRole('link', { name: /Inbox/ })).getByText('5')).toHaveAttribute(
      'data-slot',
      'menu-badge',
    );
    expect(within(screen.getByRole('link', { name: /Updates/ })).getByText('99+')).toHaveAttribute(
      'data-slot',
      'menu-badge',
    );
    expect(
      screen.getByRole('link', { name: 'Zero' }).querySelector('[data-slot="menu-badge"]'),
    ).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /Inbox/ }));
    expect(within(screen.getByRole('link', { name: /Alerts/ })).getByText('4')).toBeVisible();
    expect(onNavigate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('link', { name: /Inbox/ }));
    expect(onNavigate).toHaveBeenCalledOnce();
    unmount();

    localStorage.setItem('sm.nav.collapsed.sidebar', '["eng"]');
    renderNav({
      menuItems: [parent],
      active: child,
      groups: [{ key: 'eng', label: 'Eng', icon: '', order: 300 }],
    });
    expect(screen.getByRole('button', { name: /Inbox/ })).toBeDisabled();
    expect(screen.getByRole('link', { name: /Alerts/ })).toHaveAttribute('aria-current', 'page');

    localStorage.setItem('sm.nav.collapsed.sidebar', '[1,"stale",null]');
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const { result } = renderHook(() => useCollapsedGroups('sidebar'), { wrapper: StrictMode });
    expect(setItem).not.toHaveBeenCalled();
    act(() => {
      result.current.toggle('stale');
      result.current.toggle('access');
      result.current.toggle('c');
      result.current.toggle('c');
    });
    expect([result.current.isCollapsed('access'), result.current.isCollapsed('c')]).toEqual([
      true,
      false,
    ]);
    expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('["access"]');
    setItem.mockRestore();
  });
});
