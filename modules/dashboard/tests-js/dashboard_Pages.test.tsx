import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

const post = vi.hoisted(() => vi.fn());
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
  router: { post },
  usePage: () => ({ props: { menus: {} } }),
}));

import Doctor from '../dashboard/pages/Doctor';
import Home from '../dashboard/pages/Home';
import type { DoctorProps } from '../dashboard/ui/components/doctor/types';

configureI18n({ locale: 'en', messages: {} });

const doctorProps: DoctorProps = {
  checks: [{ id: 'pages', status: 'pass', command: null, findings: [] }],
  checks_available: true,
  migrations: [{ id: 'a3f1beef', module: 'users', message: 'add invite table', applied: true }],
  migration_commands: { generate: 'make migration', apply: 'make migrate' },
  dev_server: { running: true, rows: [{ name: 'vite', value: ':5050' }] },
  pages_routed: 26,
  stats: {
    checks_passing: 1,
    checks_total: 1,
    modules_loaded: 12,
    pending_migrations: 0,
    python_version: '3.12.4',
  },
};

const homeProps: ComponentProps<typeof Home> = {
  welcome: 'Welcome back',
  can_view_stats: true,
  total_users: 12,
  active_users_7d: 7,
  users_created_this_month: 2,
  module_count: 1,
  system_info: {
    modules: [
      { name: 'Mail', package: 'mail', status: 'loaded', url: '', admin_url: '', health: '' },
    ],
    python_version: '3.12.4',
    health_checks: [],
  },
};

describe('dashboard pages', () => {
  it('Doctor mounts with and without diagnostics and posts rerun', () => {
    const { rerender } = render(<Doctor {...doctorProps} checks_available />);
    expect(screen.getByRole('heading', { name: keys.dashboard.doctor.title })).toBeInTheDocument();
    expect(screen.getByTitle('a3f1beef')).toHaveTextContent('a3f1');
    fireEvent.click(screen.getByRole('button', { name: keys.dashboard.doctor.rerun }));
    expect(post).toHaveBeenCalledWith('/admin/doctor/rerun', expect.anything(), expect.anything());
    rerender(<Doctor {...doctorProps} checks_available={false} />);
    expect(screen.getAllByText(':5050').length).toBeGreaterThan(0);
  });

  it('Home hides stats and system deck without stats permission', () => {
    const { rerender } = render(<Home {...homeProps} />);
    expect(screen.getByText(keys.dashboard.home.stats.total_users)).toBeInTheDocument();
    expect(screen.getByText('mail')).toBeInTheDocument();

    rerender(<Home {...homeProps} can_view_stats={false} />);
    expect(screen.getByText('Welcome back')).toBeInTheDocument();
    expect(screen.queryByText(keys.dashboard.home.stats.total_users)).toBeNull();
    expect(screen.queryByText('mail')).toBeNull();
  });
});
