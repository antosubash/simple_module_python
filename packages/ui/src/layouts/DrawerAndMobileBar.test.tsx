import { act, fireEvent, render, screen } from '@testing-library/react';
import { useCallback, useRef, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const navState = vi.hoisted(() => ({ url: '/admin/background-tasks/7' }));
vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ url: navState.url, props: {} }),
  Link: ({
    href,
    children,
    ...rest
  }: { href: string; children: React.ReactNode } & Record<string, unknown>) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock('@simple-module-py/i18n', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@simple-module-py/i18n')>();
  const labels: Record<string, string> = {
    [actual.keys.ui.sidebar.open]: 'Open sidebar',
    [actual.keys.ui.sidebar.back]: 'Back',
  };
  return { ...actual, useT: () => ({ t: (key: string) => labels[key] ?? key }) };
});

import {
  type Heading,
  PageHeadingProvider,
  useReportPageHeading,
} from '../components/page-heading';
import { ExtensionRegistry, ExtensionsProvider, slots } from '../extensions';
import { MobileBar } from './MobileBar';
import { DEFAULT_SIDEBAR_THEME } from './sidebar-theme';
import { DESKTOP_SIDEBAR_QUERY, useDrawerA11y } from './useDrawerA11y';

const THEME = { ...DEFAULT_SIDEBAR_THEME, mobileTitleLabel: 'SimpleModule' };
const USER = { name: 'Ada Rowe', email: 'ada@example.com', roles: ['admin'] };
const Page = ({ heading }: { heading: Omit<Heading, 'url'> }) => {
  useReportPageHeading(heading);
  return null;
};
const bar = (extra: Partial<React.ComponentProps<typeof MobileBar>> = {}) => (
  <MobileBar
    theme={THEME}
    appName="Acme Admin"
    currentUrl={navState.url}
    user={USER}
    onOpen={() => {}}
    sidebarOpen={false}
    sidebarId="test-sidebar"
    keepMenuTrigger
    {...extra}
  />
);

function installMatchMedia(initialWidth = 40) {
  let width = initialWidth;
  const queries = new Map<
    string,
    { matches: boolean; listeners: Set<(e: MediaQueryListEvent) => void> }
  >();
  vi.stubGlobal(
    'matchMedia',
    vi.fn((q: string) => {
      const s = queries.get(q) ?? {
        matches: width >= Number.parseFloat(q.slice('(min-width: '.length)),
        listeners: new Set(),
      };
      queries.set(q, s);
      return {
        get matches() {
          return s.matches;
        },
        media: q,
        addEventListener: (_: string, fn: (e: MediaQueryListEvent) => void) => s.listeners.add(fn),
        removeEventListener: (_: string, fn: (e: MediaQueryListEvent) => void) =>
          s.listeners.delete(fn),
      };
    }),
  );
  return {
    queries,
    resize(w: number) {
      width = w;
      for (const [q, s] of queries) {
        const m = width >= Number.parseFloat(q.slice('(min-width: '.length));
        if (m !== s.matches) {
          s.matches = m;
          for (const fn of [...s.listeners]) fn({ matches: m } as MediaQueryListEvent);
        }
      }
    },
  };
}

function Drawer({ children, desktopQuery }: { children?: React.ReactNode; desktopQuery?: string }) {
  const [open, setOpen] = useState(true);
  const close = useCallback(() => setOpen(false), []);
  const ref = useRef<HTMLElement>(null);
  useDrawerA11y(open, close, ref, { desktopQuery });
  return (
    <aside ref={ref} data-testid="drawer" data-open={open}>
      {children}
    </aside>
  );
}

beforeEach(() => {
  navState.url = '/admin/background-tasks/7';
  // cast-ok: jsdom has no layout so display:none visibility is simulated via getClientRects
  vi.spyOn(HTMLElement.prototype, 'getClientRects').mockImplementation(function (
    this: HTMLElement,
  ) {
    return (this.style.display === 'none' ? [] : [{}]) as unknown as DOMRectList;
  });
});
afterEach(() => {
  document.body.style.overflow = '';
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('MobileBar and useDrawerA11y', () => {
  it('renders MobileBar fallbacks, back link, mobileAction, and topbar.actions', () => {
    const onOpen = vi.fn();
    const { rerender } = render(<PageHeadingProvider>{bar({ onOpen })}</PageHeadingProvider>);
    expect(screen.getByText('Acme Admin')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Open sidebar' }));
    expect(onOpen).toHaveBeenCalledTimes(1);

    rerender(
      <PageHeadingProvider>
        <Page
          heading={{ title: 'generate_thumbnail', back: '/admin/background-tasks', mono: true }}
        />
        {bar()}
      </PageHeadingProvider>,
    );
    expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute(
      'href',
      '/admin/background-tasks',
    );
    expect(screen.getByText('generate_thumbnail')).toHaveClass('font-mono');
    expect(screen.getByText('AR')).toBeInTheDocument();

    rerender(
      <PageHeadingProvider>
        <Page heading={{ title: 'Details', back: '/files' }} />
        {bar({ keepMenuTrigger: false })}
      </PageHeadingProvider>,
    );
    expect(screen.queryByRole('button', { name: 'Open sidebar' })).toBeNull();

    const onClick = vi.fn();
    installMatchMedia(40);
    const reg = new ExtensionRegistry();
    reg.registerSlot(slots.topbarActions, {
      id: 'b',
      order: 20,
      component: ({ surface }) => <button type="button">{`late:${surface}`}</button>,
    });
    reg.registerSlot(slots.topbarActions, {
      id: 'a',
      order: 5,
      component: ({ surface }) => <button type="button">{`early:${surface}`}</button>,
    });
    rerender(
      <ExtensionsProvider registry={reg}>
        <PageHeadingProvider>
          <Page heading={{ title: 'Files', mobileAction: { label: 'Upload', onClick } }} />
          {bar()}
        </PageHeadingProvider>
      </ExtensionsProvider>,
    );
    expect(screen.queryByText('AR')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(
      screen
        .getByRole('button', { name: 'early:mobile' })
        .compareDocumentPosition(screen.getByRole('button', { name: 'late:mobile' })) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('traps focus skipping hidden/inert nodes, restores scroll priority, and cleans up listeners', () => {
    const media = installMatchMedia(47);
    document.body.style.setProperty('overflow', 'scroll', 'important');
    render(<button type="button">opener</button>);
    const opener = screen.getByRole('button', { name: 'opener' });
    opener.focus();

    const view = render(
      <Drawer desktopQuery="(min-width: 48rem)">
        <button type="button" style={{ display: 'none' }}>
          css
        </button>
        <button type="button">visible</button>
        <div hidden>
          <button type="button">attr</button>
        </div>
        <div inert>
          <button type="button">inert</button>
        </div>
      </Drawer>,
    );
    const visible = screen.getByRole('button', { name: 'visible' });
    expect(document.activeElement).toBe(visible);
    fireEvent.keyDown(visible, { key: 'Tab' });
    expect([
      document.activeElement,
      document.body.style.overflow,
      document.body.style.getPropertyPriority('overflow'),
    ]).toEqual([visible, 'hidden', 'important']);

    act(() => media.resize(48));
    expect([
      screen.getByTestId('drawer').dataset.open,
      document.body.style.overflow,
      document.activeElement,
    ]).toEqual(['false', 'scroll', opener]);
    act(() => media.resize(47));
    expect(screen.getByTestId('drawer')).toHaveAttribute('inert');
    view.rerender(<Drawer />);
    expect(media.queries.get('(min-width: 48rem)')?.listeners.size).toBe(0);
    view.unmount();
    expect(media.queries.get(DESKTOP_SIDEBAR_QUERY)?.listeners.size).toBe(0);
  });
});
