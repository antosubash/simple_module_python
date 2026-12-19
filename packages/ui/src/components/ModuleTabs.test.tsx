import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { MenuItem } from '../types';
import { ModuleTabs } from './ModuleTabs';

const page = vi.hoisted(() => ({
  url: '/admin/newsletter/segments/3',
  props: { menus: { sidebar: [] as MenuItem[], adminSidebar: [] as MenuItem[] } },
}));
vi.mock('@inertiajs/react', () => ({
  usePage: () => page,
  Link: ({ href, children, ...rest }: React.ComponentProps<'a'>) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
const parent: MenuItem = {
  key: 'nl.campaigns',
  label: 'Campaigns',
  url: '/admin/newsletter/',
  icon: 'mail',
  children: [
    { key: 'nl.segments', label: 'Segments', url: '/admin/newsletter/segments', icon: 'users' },
    { key: 'nl.settings', label: 'Settings', url: '/admin/newsletter/settings', icon: 'settings' },
  ],
};

beforeEach(() => {
  page.url = '/admin/newsletter/segments/3';
  page.props.menus.sidebar = [];
  page.props.menus.adminSidebar = [parent];
});

describe('ModuleTabs', () => {
  test('renders parent/child tabs, defaults to app sidebar, supports keyless items, and hides outside subtrees', () => {
    const { container, rerender } = render(<ModuleTabs section="adminSidebar" />);
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual([
      'Campaigns',
      'Segments',
      'Settings',
    ]);
    expect([
      screen.getByRole('tab', { name: 'Segments' }).getAttribute('aria-selected'),
      screen.getByRole('tab', { name: 'Segments' }).getAttribute('href'),
    ]).toEqual(['true', '/admin/newsletter/segments']);

    page.url = '/admin/newsletter/';
    page.props.menus.sidebar = [parent];
    rerender(<ModuleTabs />);
    expect(screen.getByRole('tab', { name: 'Campaigns' })).toHaveAttribute('aria-selected', 'true');

    page.props.menus.adminSidebar = [
      {
        label: 'Tasks',
        url: '/tasks',
        icon: '',
        children: [{ label: 'Logs', url: '/logs', icon: '' }],
      },
      { label: 'Dashboard', url: '/dashboard', icon: '' },
    ];
    page.url = '/logs/3';
    rerender(<ModuleTabs section="adminSidebar" />);
    expect(screen.getByRole('tab', { name: 'Logs' })).toHaveAttribute('aria-selected', 'true');

    page.url = '/dashboard';
    rerender(<ModuleTabs section="adminSidebar" />);
    expect(container).toBeEmptyDOMElement();
  });

  test('selects child when container shares URL and activates linked tab via Space/Enter', async () => {
    page.props.menus.adminSidebar = [{ ...parent, url: '/admin/newsletter/segments/' }];
    render(<ModuleTabs section="adminSidebar" />);
    expect([
      screen.getByRole('tab', { name: 'Segments' }).getAttribute('aria-selected'),
      screen.getByRole('tab', { name: 'Campaigns' }).getAttribute('aria-selected'),
    ]).toEqual(['true', 'false']);

    const user = userEvent.setup();
    const settings = screen.getByRole('tab', { name: 'Settings' });
    const navigate = vi.fn((e: Event) => e.preventDefault());
    settings.addEventListener('click', navigate);
    screen.getByRole('tab', { name: 'Segments' }).focus();
    await user.keyboard('{ArrowRight} ');
    await user.keyboard('{Enter}');
    expect(navigate).toHaveBeenCalledTimes(2);
  });
});
