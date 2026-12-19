import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({ usePage: () => ({ url: '/admin/background-tasks/7' }) }));

import { PageShell } from './PageShell';
import { PageHeadingProvider, usePageChrome, useReportPageHeading } from './page-heading';

function Probe() {
  const chrome = usePageChrome('/admin/background-tasks/7');
  if (!chrome) return <span data-testid="chrome">none</span>;
  return (
    <>
      <span data-testid="chrome">
        {[
          chrome.title,
          chrome.section ?? '-',
          chrome.back ?? '-',
          chrome.mono ? 'mono' : '-',
          chrome.mobileAction?.label ?? '-',
          chrome.mobileAction?.href ?? '-',
        ].join('|')}
      </span>
      {chrome.mobileAction?.onClick && (
        <button type="button" onClick={chrome.mobileAction.onClick}>
          run
        </button>
      )}
    </>
  );
}
function LegacyPage() {
  useReportPageHeading('Role editor', '/admin/users');
  return null;
}

describe('PageShell and PageHeadingProvider', () => {
  it('reports title, back, mono, mobileAction, and positional useReportPageHeading', () => {
    const onClick = vi.fn();
    const { rerender } = render(
      <PageHeadingProvider>
        <PageShell
          title="generate_thumbnail"
          section="/admin/background-tasks"
          back="/admin/background-tasks"
          mono
          mobileAction={{ label: '+ Add', href: '/admin/users/add' }}
        >
          body
        </PageShell>
        <Probe />
      </PageHeadingProvider>,
    );
    expect(screen.getByTestId('chrome')).toHaveTextContent(
      'generate_thumbnail|/admin/background-tasks|/admin/background-tasks|mono|+ Add|/admin/users/add',
    );

    rerender(
      <PageHeadingProvider>
        <PageShell
          title="Users"
          leading={<span data-testid="avatar">DR</span>}
          badge={<span data-testid="badge">active</span>}
          description={<em>Member since 2026</em>}
          titleClassName="font-mono"
          mobileAction={{ label: '+ Add', onClick }}
        >
          body
        </PageShell>
        <Probe />
      </PageHeadingProvider>,
    );
    expect(screen.getByTestId('chrome')).toHaveTextContent('Users|-|-|-|+ Add|-');
    expect([
      screen.getByTestId('avatar'),
      screen.getByTestId('badge'),
      screen.getByText('Member since 2026'),
    ]).toHaveLength(3);
    expect(screen.getByRole('heading', { level: 1 })).toHaveClass('font-mono');
    fireEvent.click(screen.getByRole('button', { name: 'run' }));
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(
      <PageHeadingProvider>
        <LegacyPage />
        <Probe />
      </PageHeadingProvider>,
    );
    expect(screen.getByTestId('chrome')).toHaveTextContent('Role editor|/admin/users|-|-|-|-');
  });
});
