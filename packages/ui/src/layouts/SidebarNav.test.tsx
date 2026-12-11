import { configureI18n } from '@simple-module-py/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { MenuItem } from '../types';

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: {} }),
  Link: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock('./AdminSectionLink', () => ({ AdminSectionLink: () => <a href="/admin">admin</a> }));

import { SidebarNav } from './SidebarNav';
import { DEFAULT_SIDEBAR_THEME } from './sidebar-theme';

beforeEach(() => {
  localStorage.clear();
  configureI18n({
    locale: 'en',
    messages: {
      'ui.nav.expand_children': 'Expand {label}',
      'ui.nav.collapse_children': 'Collapse {label}',
    },
  });
});

const theme = { ...DEFAULT_SIDEBAR_THEME, mobileTitleLabel: 'App' };
const items: MenuItem[] = [
  { label: 'Home', url: '/', icon: 'home' },
  { label: 'Users', url: '/users/', icon: 'users', group: 'Access' },
  { label: 'Roles', url: '/roles/', icon: 'users', group: 'Access' },
];

function renderNav(props: Partial<React.ComponentProps<typeof SidebarNav>> = {}) {
  return render(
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
}

describe('SidebarNav', () => {
  test('renders one header per named group and every item', () => {
    renderNav();
    expect(screen.getAllByText('Access')).toHaveLength(1);
    for (const item of items) expect(screen.getByRole('link', { name: item.label })).toBeVisible();
  });

  test('highlights only the active item', () => {
    renderNav();
    expect(screen.getByRole('link', { name: 'Users' }).className).toContain(theme.activeClass);
    expect(screen.getByRole('link', { name: 'Roles' }).className).not.toContain(theme.activeClass);
  });

  test('shows the admin link and the footer slot only when asked', () => {
    const { rerender } = renderNav();
    expect(screen.queryByRole('link', { name: 'admin' })).toBeNull();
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
    expect(screen.getByRole('link', { name: 'admin' })).toBeVisible();
    expect(screen.getByText('slot')).toBeVisible();
  });
  test('nav links carry no tooltip trigger that would swallow Escape in the drawer', () => {
    renderNav();
    for (const item of items) {
      expect(screen.getByRole('link', { name: item.label })).not.toHaveAttribute('data-state');
    }
  });
});

describe('collapsible groups', () => {
  const groupedItems: MenuItem[] = [
    { label: 'Home', url: '/', icon: 'home', groupKey: '' },
    { label: 'Users', url: '/users/', icon: 'users', group: 'Old access', groupKey: 'access' },
    { label: 'Files', url: '/files/', icon: 'file', group: 'Old content', groupKey: 'content' },
    { label: 'Tools', url: '/tools/', icon: 'settings', group: 'Tools', groupKey: 'adhoc:Tools' },
  ];
  const groups = [
    { key: 'content', label: 'Content', icon: 'file', order: 200 },
    { key: 'access', label: 'Access', icon: 'users', order: 100 },
  ];
  const props = { menuItems: groupedItems, groups, active: null };

  test('uses supplied header order and label, retains unknown groups, leaves Home headerless', () => {
    renderNav(props);
    expect(screen.getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Content',
      'Access',
      'Tools',
    ]);
    expect(screen.getByRole('link', { name: 'Home' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Tools' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Home' })).toBeNull();
    expect(screen.getAllByRole('link')[0]).toHaveTextContent('Home');
  });

  test('toggles rows and persists stable group keys across remounts', () => {
    const view = renderNav(props);
    fireEvent.click(screen.getByRole('button', { name: 'Access' }));
    expect(screen.getByRole('button', { name: 'Access' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull();
    expect(JSON.parse(localStorage.getItem('sm.nav.collapsed.sidebar') ?? 'null')).toEqual([
      'access',
    ]);
    view.unmount();
    renderNav(props);
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Access' }));
    expect(screen.getByRole('link', { name: 'Users' })).toBeVisible();
    expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('[]');
  });

  test('keeps the active group open even if stored collapsed', () => {
    localStorage.setItem('sm.nav.collapsed.sidebar', '["access"]');
    renderNav({ ...props, active: groupedItems[1] });
    expect(screen.getByRole('button', { name: 'Access' })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'Access' })).toBeDisabled();
    expect(screen.getByRole('link', { name: 'Users' })).toBeVisible();
  });

  test.each(['{', '{}', 'null'])('ignores corrupt stored state: %s', (value) => {
    localStorage.setItem('sm.nav.collapsed.sidebar', value);
    renderNav(props);
    expect(screen.getByRole('button', { name: 'Access' })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('link', { name: 'Users' })).toBeVisible();
  });

  test('isolates app and admin collapse state', () => {
    localStorage.setItem('sm.nav.collapsed.sidebar', '["access"]');
    renderNav({ ...props, section: 'adminSidebar' });
    expect(screen.getByRole('link', { name: 'Users' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Content' }));
    expect(localStorage.getItem('sm.nav.collapsed.adminSidebar')).toBe('["content"]');
    expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('["access"]');
  });

  test('legacy payloads still group and collapse by item.group', () => {
    renderNav({ active: null });
    fireEvent.click(screen.getByRole('button', { name: 'Access' }));
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Home' })).toBeVisible();
  });
});

describe('nested items', () => {
  const child: MenuItem = {
    key: 'nl.segments',
    label: 'Segments',
    url: '/newsletter/segments',
    icon: 'users',
  };
  const parent: MenuItem = {
    key: 'nl.campaigns',
    label: 'Campaigns',
    url: '/newsletter',
    icon: 'mail',
    group: 'Engagement',
    groupKey: 'engagement',
    children: [child],
  };

  test('children start hidden and the separate disclosure toggles them without navigating', () => {
    const onNavigate = vi.fn();
    renderNav({ menuItems: [parent], active: null, onNavigate });
    expect(screen.queryByRole('link', { name: 'Segments' })).toBeNull();
    const disclosure = screen.getByRole('button', { name: /Campaigns/ });
    expect(disclosure).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(disclosure);
    expect(screen.getByRole('link', { name: 'Segments' })).toBeVisible();
    expect(onNavigate).not.toHaveBeenCalled();
    fireEvent.click(disclosure);
    expect(screen.queryByRole('link', { name: 'Segments' })).toBeNull();
    fireEvent.click(screen.getByRole('link', { name: 'Campaigns' }));
    expect(onNavigate).toHaveBeenCalledOnce();
  });

  test.each([parent, child])(
    'opens the active subtree for $label and its collapsed group',
    (active) => {
      localStorage.setItem('sm.nav.collapsed.sidebar', '["engagement"]');
      renderNav({
        menuItems: [parent],
        active,
        groups: [{ key: 'engagement', label: 'Engagement', icon: '', order: 300 }],
      });
      expect(screen.getByRole('button', { name: 'Engagement' })).toHaveAttribute(
        'aria-expanded',
        'true',
      );
      expect(screen.getByRole('button', { name: /Campaigns/ })).toHaveAttribute(
        'aria-expanded',
        'true',
      );
      expect(screen.getByRole('button', { name: /Campaigns/ })).toBeDisabled();
      expect(screen.getByRole('link', { name: 'Segments' })).toBeVisible();
      expect(screen.getByRole('link', { name: active.label })).toHaveAttribute(
        'aria-current',
        'page',
      );
      const otherLabel = active === child ? 'Campaigns' : 'Segments';
      expect(screen.getByRole('link', { name: otherLabel })).not.toHaveAttribute('aria-current');
    },
  );
});
