import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { render, screen, within } from '@testing-library/react';
import { describe, expect, test } from 'vitest';

configureI18n({
  locale: 'en',
  messages: {
    'dashboard.doctor.stat_checks_passing': 'Checks passing',
    'dashboard.doctor.stat_checks_total': '/ {count}',
    'dashboard.doctor.stat_checks_unavailable': 'not available',
    'dashboard.doctor.stat_modules_loaded': 'Modules loaded',
    'dashboard.doctor.stat_pending_migrations': 'Pending migrations',
    'dashboard.doctor.stat_python': 'Python',
  },
});

import { buildDoctorReport } from '../dashboard/ui/components/doctor/report';
import { StatsRow } from '../dashboard/ui/components/doctor/StatsRow';
import type { DoctorProps } from '../dashboard/ui/components/doctor/types';

const STATS = {
  checks_passing: 0,
  checks_total: 8,
  modules_loaded: 12,
  pending_migrations: 0,
  python_version: '3.12.4',
};

const PROPS: DoctorProps = {
  checks: [{ id: 'pages', status: 'unknown', command: null, findings: [] }],
  checks_available: false,
  migrations: [{ id: 'a3f1beef', module: 'users', message: 'add invite table', applied: true }],
  migration_commands: { generate: 'make migrations', apply: 'make migrate' },
  dev_server: { running: true, rows: [{ name: 'vite', value: ':5050' }] },
  pages_routed: 26,
  stats: STATS,
};

const LABELS = {
  title: 'Doctor',
  checks: 'Checks',
  checksUnavailable: 'not available (diagnostics run in development only)',
  migrations: 'Migrations',
  devServer: 'Dev server',
  applied: 'applied',
  pending: 'pending',
  checkLabels: { pages: 'Orphan pages' },
};

function checksCard(): HTMLElement {
  const card = screen.getByText('Checks passing').closest('[data-slot="card"]');
  if (!card) throw new Error('Checks passing card not found');
  return card as HTMLElement;
}

describe('doctor stats and report', () => {
  test('StatsRow distinguishes ran tally from unavailable checks and unknown migrations', () => {
    const { rerender } = render(
      <StatsRow stats={{ ...STATS, checks_passing: 7 }} available={true} />,
    );
    expect(within(checksCard()).getByText('7')).toBeInTheDocument();
    expect(within(checksCard()).getByText('/ 8')).toBeInTheDocument();

    rerender(<StatsRow stats={{ ...STATS, pending_migrations: null }} available={false} />);
    const unavailable = within(checksCard());
    expect(unavailable.queryByText('0')).not.toBeInTheDocument();
    expect(unavailable.getByText('not available')).toBeInTheDocument();
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('12')).toBeInTheDocument();
    expect(screen.getByText('3.12.4')).toBeInTheDocument();
  });

  test('buildDoctorReport avoids 0/8 when unavailable and includes sections', () => {
    const unavailable = buildDoctorReport(
      { ...PROPS, stats: { ...STATS, pending_migrations: null } },
      LABELS,
    );
    expect(unavailable).toContain('Checks: not available (diagnostics run in development only)');
    expect(unavailable).not.toContain('0/8');
    expect(unavailable).toContain('pending migrations —');
    expect(unavailable).toContain('a3f1beef [users] add invite table — applied');
    expect(unavailable).toContain('vite :5050');

    const ran = buildDoctorReport(
      { ...PROPS, checks_available: true, stats: { ...STATS, checks_passing: 7 } },
      LABELS,
    );
    expect(ran).toContain('Checks: 7/8');
  });
});
