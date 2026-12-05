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
  test('renders parent and children as linked tabs in the selected section', () => {
    render(<ModuleTabs section="adminSidebar" />);
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Campaigns',
      'Segments',
      'Settings',
    ]);
    expect(screen.getByRole('tab', { name: 'Segments' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Segments' })).toHaveAttribute(
      'href',
      '/admin/newsletter/segments',
    );
    expect(screen.getByRole('tab', { name: 'Campaigns' })).toHaveAttribute(
      'aria-selected',
      'false',
    );
  });

  test('defaults to the app sidebar and selects the parent on its own URL', () => {
    page.url = '/admin/newsletter/';
    page.props.menus.sidebar = [parent];
    render(<ModuleTabs />);
    expect(screen.getByRole('tab', { name: 'Campaigns' })).toHaveAttribute('aria-selected', 'true');
  });

  test('supports legacy entries without keys', () => {
    page.props.menus.adminSidebar = [
      {
        label: 'Tasks',
        url: '/tasks',
        icon: '',
        children: [{ label: 'Logs', url: '/logs', icon: '' }],
      },
    ];
    page.url = '/logs/3';
    render(<ModuleTabs section="adminSidebar" />);
    expect(screen.getByRole('tab', { name: 'Logs' })).toHaveAttribute('aria-selected', 'true');
  });

  test.each(['/unrelated', '/dashboard'])('renders nothing outside a parent subtree: %s', (url) => {
    page.url = url;
    page.props.menus.adminSidebar.push({ label: 'Dashboard', url: '/dashboard', icon: '' });
    const { container } = render(<ModuleTabs section="adminSidebar" />);
    expect(container).toBeEmptyDOMElement();
  });

  test('does not select a shorter parent subtree when another top-level entry is active', () => {
    page.props.menus.adminSidebar.push({
      label: 'Reports',
      url: '/admin/newsletter/reports',
      icon: '',
    });
    page.url = '/admin/newsletter/reports';
    const { container } = render(<ModuleTabs section="adminSidebar" />);
    expect(container).toBeEmptyDOMElement();
  });
});

test('selects the child tab when its restricted container shares its URL', () => {
  page.props.menus.adminSidebar = [{ ...parent, url: '/admin/newsletter/segments/' }];
  render(<ModuleTabs section="adminSidebar" />);
  expect(screen.getByRole('tab', { name: 'Segments' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('tab', { name: 'Campaigns' })).toHaveAttribute('aria-selected', 'false');
});

test.each([' ', '{Enter}'])('activates a linked tab exactly once with %s', async (key) => {
  render(<ModuleTabs section="adminSidebar" />);
  const user = userEvent.setup();
  const settings = screen.getByRole('tab', { name: 'Settings' });
  const navigate = vi.fn((event: Event) => event.preventDefault());
  settings.addEventListener('click', navigate);
  screen.getByRole('tab', { name: 'Segments' }).focus();
  await user.keyboard('{ArrowRight}');
  expect(settings).toHaveFocus();
  await user.keyboard(key);
  expect(navigate).toHaveBeenCalledOnce();
});
