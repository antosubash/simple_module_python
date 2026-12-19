import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { MenuItem } from '../types';

let PAGE_PERMISSIONS: string[] = [];
vi.mock('@inertiajs/react', () => ({
  usePage: () => ({
    url: '/dashboard/',
    props: {
      auth: { permissions: PAGE_PERMISSIONS },
      i18n: { locale: 'en', supportedLocales: ['en'], messages: {} },
    },
  }),
  router: { visit: vi.fn(), post: vi.fn() },
  Link: ({
    href,
    method,
    as: renderAs,
    children,
    ...rest
  }: { href: string; method?: string; as?: string; children: React.ReactNode } & Record<
    string,
    unknown
  >) =>
    renderAs === 'button' ? (
      <button type="button" data-href={href} data-method={method} {...rest}>
        {children}
      </button>
    ) : (
      <a href={href} {...rest}>
        {children}
      </a>
    ),
}));
vi.mock('@simple-module-py/i18n', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@simple-module-py/i18n')>();
  const labels: Record<string, string> = {
    [actual.keys.ui.topbar.log_out]: 'Log out',
    [actual.keys.ui.switcher.single_locale]: 'Only EN is enabled',
    [actual.keys.ui.command_palette.trigger]: 'Search',
  };
  return { ...actual, useT: () => ({ t: (k: string) => labels[k] ?? k }) };
});

import { ExtensionRegistry, ExtensionsProvider, slots } from '../extensions';
import { AppTopbar, activeSection, findSection } from './AppTopbar';

const item = (label: string, url: string): MenuItem => ({ label, url, icon: 'grid' });
const NAV: MenuItem[] = [
  item('Dashboard', '/dashboard/'),
  item('Users', '/users/admin'),
  item('Files', '/file_storage'),
  item('Background tasks', '/admin/background-tasks'),
];
const LOGOUT: MenuItem = { label: 'Logout', url: '/users/logout', icon: 'log-out', method: 'post' };
const PROFILE: MenuItem = { label: 'Profile', url: '/users/profile', icon: 'user' };

describe('AppTopbar', () => {
  it('activeSection and findSection resolve longest prefix matches and exact sections', () => {
    expect([
      activeSection(NAV, '/users/admin')?.label,
      activeSection(NAV, 'http://localhost:8300/users/admin/add')?.label,
      activeSection(NAV, '/file_storage?q=logo')?.label,
      activeSection(NAV, '/permissions/roles/editor'),
      activeSection([], '/users/admin'),
      activeSection(
        [item('Admin', '/admin'), item('Background tasks', '/admin/background-tasks')],
        '/admin/background-tasks/workers',
      )?.label,
    ]).toEqual(['Users', 'Users', 'Files', null, null, 'Background tasks']);

    const child = item('Logs', '/tasks/logs');
    const container = { ...item('Tasks', '/tasks/logs/'), children: [child] };
    expect([
      findSection([container], '/tasks/logs'),
      findSection([container], '/tasks/logs/3'),
    ]).toEqual([child, null]);
    expect(
      activeSection(
        [{ ...item('Help', '/help'), children: [item('Topics', '/help/topics')] }],
        '/help/topics/3',
      )?.label,
    ).toBe('Help');
  });

  it('prefers log-out POST item, omits when absent, and renders ordered permitted topbar.actions', () => {
    vi.stubGlobal('matchMedia', (q: string) => ({
      matches: q === '(min-width: 64rem)',
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    try {
      PAGE_PERMISSIONS = ['notifications.read'];
      const reg = new ExtensionRegistry();
      reg.registerSlot(slots.topbarActions, {
        id: 'b',
        order: 20,
        component: ({ surface }) => <button type="button">{`second:${surface}`}</button>,
      });
      reg.registerSlot(slots.topbarActions, {
        id: 'a',
        order: 10,
        permission: 'notifications.read',
        component: ({ surface }) => <button type="button">{`first:${surface}`}</button>,
      });
      reg.registerSlot(slots.topbarActions, {
        id: 'c',
        order: 5,
        permission: 'secret.read',
        component: () => <button type="button">hidden</button>,
      });
      const bulk: MenuItem = {
        label: 'Clear',
        url: '/admin/cache/clear',
        icon: 'trash',
        method: 'post',
      };

      const { rerender } = render(
        <ExtensionsProvider registry={reg}>
          <AppTopbar
            navItems={NAV}
            accountItems={[PROFILE, bulk, LOGOUT]}
            currentUrl="/dashboard/"
            activeMenuItem={null}
          />
        </ExtensionsProvider>,
      );
      const btn = screen.getByRole('button', { name: 'Log out' });
      expect([btn.getAttribute('data-method'), btn.getAttribute('data-href')]).toEqual([
        'post',
        '/users/logout',
      ]);
      expect(screen.queryByRole('button', { name: 'hidden' })).toBeNull();
      const first = screen.getByRole('button', { name: 'first:desktop' });
      const second = screen.getByRole('button', { name: 'second:desktop' });
      const locale = screen.getByTitle('Only EN is enabled');
      expect(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(
        second.compareDocumentPosition(locale) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();

      rerender(
        <AppTopbar
          navItems={NAV}
          accountItems={[PROFILE]}
          currentUrl="/dashboard/"
          activeMenuItem={null}
        />,
      );
      expect(screen.queryByRole('button', { name: 'Log out' })).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
