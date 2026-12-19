import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MenuItem } from '../types';

const state = vi.hoisted(() => ({ appName: 'Acme' as string | null, navbar: [] as MenuItem[] }));
vi.mock('@inertiajs/react', () => ({
  usePage: () => ({
    url: '/help/topics/?q=search#intro',
    props: {
      branding: state.appName ? { appName: state.appName, logoUrl: null, banner: null } : undefined,
      auth: { user: null, isAuthenticated: true, permissions: [] },
      menus: { navbar: state.navbar, sidebar: [], adminSidebar: [], userDropdown: [] },
      homeUrl: '/home/',
    },
  }),
  Head: () => null,
  Link: ({
    href,
    children,
    as,
    method: _m,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    as?: string;
    method?: string;
  }) =>
    as === 'button' ? (
      <button type="button" {...rest}>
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
    [actual.keys.ui.nav.admin]: 'Administration',
    [actual.keys.ui.public_nav.open_menu]: 'Open menu',
    [actual.keys.ui.public_nav.close_menu]: 'Close menu',
  };
  return { ...actual, useT: () => ({ t: (key: string) => labels[key] ?? key }) };
});
vi.mock('../components/BrandingFooter', () => ({ BrandingFooter: () => null }));

import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { AdminSectionLink } from './AdminSectionLink';
import { AuthCardShell } from './AuthCardShell';
import { AuthSplitAside } from './AuthSplitAside';
import { PublicLayout } from './PublicLayout';

beforeEach(() => {
  state.appName = 'Acme';
  state.navbar.length = 0;
});

describe('AuthLayouts', () => {
  it('renders AdminSectionLink, AuthSplitAside, and AuthCardShell variants/caption/toaster', async () => {
    const { container, rerender, unmount } = render(
      <AdminSectionLink adminItems={[]} className="" onNavigate={() => {}} />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(
      <AdminSectionLink
        adminItems={[{ label: 'Users', url: '/admin/users/', icon: 'users' }]}
        className=""
        onNavigate={() => {}}
      />,
    );
    expect(screen.getByRole('link', { name: 'Administration' })).toHaveAttribute('href', '/admin');

    rerender(
      <AuthSplitAside
        heading="One admin surface."
        body="Users, settings, files."
        checks={['Sessions built in', 'Keycloak SSO']}
      />,
    );
    expect(screen.getByRole('heading', { name: 'One admin surface.' })).toBeInTheDocument();
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByText(new RegExp(`© ${new Date().getFullYear()} Acme`))).toBeInTheDocument();

    rerender(
      <AuthCardShell variant="split-dark" aside={<p>Aside</p>}>
        <form aria-label="Sign in">
          <Input aria-label="Email" />
          <Button size="lg">Sign in</Button>
        </form>
      </AuthCardShell>,
    );
    expect(container.querySelector('.bg-landing-bg')).not.toBeNull();
    expect(screen.queryByText('python')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Email' })).toHaveAttribute('data-slot', 'input');
    expect(screen.getByRole('button', { name: 'Sign in' })).toHaveAttribute('data-size', 'lg');

    rerender(
      <AuthCardShell variant="split-light" aside={<p>Light</p>} width="lg">
        <form aria-label="Register" />
      </AuthCardShell>,
    );
    expect(screen.getByText('Light').closest('[class*="bg-secondary/"]')).not.toContainElement(
      screen.getByRole('form', { name: 'Register' }),
    );

    state.appName = 'SimpleModule';
    rerender(<AuthCardShell tone="destructive">content</AuthCardShell>);
    expect(screen.getByText('python')).toBeInTheDocument();
    expect(container.querySelector('[class*="border-red-500/35"]')).not.toBeNull();

    await act(async () => {
      toast.success('Probe toast');
    });
    expect(await screen.findByText('Probe toast')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-sonner-toaster]')).toHaveLength(1);
    toast.dismiss();
    unmount();
  });

  it('PublicLayout links homeUrl, marks active GET item, restores focus on Escape, and mounts toaster', async () => {
    const { unmount } = render(<PublicLayout>body</PublicLayout>);
    expect(
      within(screen.getByRole('navigation'))
        .getAllByRole('link')
        .map((l) => l.getAttribute('href')),
    ).toEqual(['/', '/home/']);
    unmount();

    state.navbar.push(
      { label: 'Help', url: '/help/', icon: '' },
      { label: 'External', url: 'https://example.com/help/topics', icon: '' },
      { label: 'Refresh session', url: '/session', method: 'post', icon: '' },
      { label: 'Topics', url: '/help/topics', method: 'get', icon: '' },
    );
    const user = userEvent.setup();
    render(<PublicLayout>body</PublicLayout>);
    const nav = within(screen.getByRole('navigation'));
    const toggle = nav.getByRole('button', { name: 'Open menu' });
    toggle.focus();
    await user.keyboard('{Enter}');
    for (const link of nav.getAllByRole('link', { name: 'Topics' }))
      expect(link).toHaveAttribute('aria-current', 'page');
    for (const name of ['Help', 'External'])
      for (const l of nav.getAllByRole('link', { name }))
        expect(l).not.toHaveAttribute('aria-current');

    const consume = (e: KeyboardEvent) => e.preventDefault();
    document.addEventListener('keydown', consume, { capture: true });
    await user.keyboard('{Escape}');
    document.removeEventListener('keydown', consume, { capture: true });
    expect(nav.getByRole('button', { name: 'Close menu' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );

    nav.getAllByRole('link', { name: 'Topics' })[1].focus();
    await user.keyboard('{Escape}');
    expect(toggle).toHaveFocus();

    await act(async () => {
      toast.success('Public toast probe');
    });
    expect(await screen.findByText('Public toast probe')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-sonner-toaster]')).toHaveLength(1);
    toast.dismiss();
  });
});
