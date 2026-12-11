import { configureI18n } from '@simple-module-py/i18n';
import { fireEvent, render, screen, within } from '@testing-library/react';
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
vi.mock('./AdminSectionLink', () => ({ AdminSectionLink: () => null }));

import { SidebarNav } from './SidebarNav';
import { DEFAULT_SIDEBAR_THEME } from './sidebar-theme';

const theme = { ...DEFAULT_SIDEBAR_THEME, mobileTitleLabel: 'App' };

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

function renderNav(menuItems: MenuItem[], active: MenuItem | null = null) {
  return render(
    <SidebarNav
      menuItems={menuItems}
      adminItems={[]}
      active={active}
      theme={theme}
      showAdminLink={false}
      onNavigate={() => {}}
    />,
  );
}

describe('SidebarNav badges', () => {
  test('renders badges for positive flat and dotted prop paths and caps at 99+', () => {
    PAGE_PROPS = {
      unread: 5,
      notifications: { unreadCount: 120 },
    };
    const items: MenuItem[] = [
      { label: 'Inbox', url: '/inbox', icon: 'mail', badgeProp: 'unread' },
      {
        label: 'Notifications',
        url: '/notifications',
        icon: 'bell',
        badgeProp: 'notifications.unreadCount',
      },
      { label: 'Home', url: '/', icon: 'home' },
    ];
    renderNav(items);

    const inboxLink = screen.getByRole('link', { name: /Inbox/ });
    expect(within(inboxLink).getByText('5')).toHaveAttribute('data-slot', 'menu-badge');

    const notificationsLink = screen.getByRole('link', { name: /Notifications/ });
    expect(within(notificationsLink).getByText('99+')).toHaveAttribute('data-slot', 'menu-badge');

    const homeLink = screen.getByRole('link', { name: 'Home' });
    expect(homeLink.querySelector('[data-slot="menu-badge"]')).toBeNull();
  });

  test('hides badges for zero, negative, non-numeric, or missing prop paths', () => {
    PAGE_PROPS = {
      zero: 0,
      negative: -4,
      text: '3',
      decimal: 1.5,
      nested: { empty: null },
    };
    const items: MenuItem[] = [
      { label: 'Zero', url: '/zero', icon: 'home', badgeProp: 'zero' },
      { label: 'Negative', url: '/neg', icon: 'home', badgeProp: 'negative' },
      { label: 'Text', url: '/text', icon: 'home', badgeProp: 'text' },
      { label: 'Decimal', url: '/dec', icon: 'home', badgeProp: 'decimal' },
      { label: 'Null', url: '/null', icon: 'home', badgeProp: 'nested.empty' },
      { label: 'Missing', url: '/missing', icon: 'home', badgeProp: 'does.not.exist' },
    ];
    const { container } = renderNav(items);
    expect(container.querySelectorAll('[data-slot="menu-badge"]')).toHaveLength(0);
  });

  test('renders badges on nested children and adapts contrast for active items', () => {
    PAGE_PROPS = { alerts: { pending: 3 }, inbox: { count: 9 } };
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
      badgeProp: 'inbox.count',
      children: [child],
    };
    renderNav([parent], parent);

    const parentBadge = within(screen.getByRole('link', { name: /Inbox/ })).getByText('9');
    expect(parentBadge.className).toContain('bg-primary-foreground');
    expect(parentBadge.className).toContain('text-primary');

    const childBadge = within(screen.getByRole('link', { name: /Alerts/ })).getByText('3');
    expect(childBadge.className).toContain('bg-primary');
    expect(childBadge.className).toContain('text-primary-foreground');
    expect(childBadge.className).not.toContain('bg-primary-foreground');
  });

  test('keeps nested child badge hidden while parent is collapsed and shows it when expanded', () => {
    PAGE_PROPS = { alerts: { pending: 4 } };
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
      children: [child],
    };
    renderNav([parent]);

    expect(screen.queryByText('4')).not.toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /Inbox/ }));
    expect(screen.getByText('4')).toBeVisible();
  });
});
