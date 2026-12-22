import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

let pageProps: Record<string, unknown> = {};
vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: pageProps, url: '/x' }),
  router: { on: () => () => {} },
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { useLeaveGuard } from '@simple-module-py/ui/hooks/useLeaveGuard';
import { OrgSwitcher } from '../tenants/ui/components/OrgSwitcher';

configureI18n({
  locale: 'en',
  messages: {
    'tenants.switcher.heading': 'Switch organisation',
    'tenants.switcher.current': 'Current organisation: {name}',
    'tenants.switcher.menu_label': 'Organisation: {name}. Switch organisation',
    'tenants.switcher.choose': 'Choose organisation',
    'tenants.switcher.create_or_join': 'Create or join an organisation',
    'tenants.switcher.create_or_join_short': 'Create or join',
    'tenants.switcher.unsaved': 'Discard and switch?',
    'tenants.switcher.manage': 'Manage organisations',
    'tenants.index.toast_switch_failed': 'Could not switch organisation',
  },
});

const acme = { id: 'a', name: 'Acme' };
const globex = { id: 'g', name: 'Globex' };

type Org = typeof acme;
function props(organisations: Org[], active: Org | null, extra: Record<string, unknown> = {}) {
  pageProps = {
    auth: { user: { id: 'u' } },
    orgSwitcher: { activeId: active?.id ?? null, organisations },
    ...extra,
  };
}

beforeEach(() => {
  props([acme, globex], globex);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test('renders nothing when the server sends no switcher data', () => {
  pageProps = { auth: { user: { id: 'u' } } };
  const { container } = render(<OrgSwitcher />);
  expect(container).toBeEmptyDOMElement();
});

test("a page's own `tenant` prop does not affect it", () => {
  props([acme, globex], globex, { tenant: { id: 'x', name: 'A page prop' } });
  render(<OrgSwitcher />);
  expect(screen.getByRole('button', { name: /Organisation: Globex/ })).toBeInTheDocument();
});

test('several organisations and none active: the button says what to do', () => {
  props([acme, globex], null);
  render(<OrgSwitcher />);
  expect(screen.getByRole('button', { name: 'Choose organisation' })).toBeInTheDocument();
});

test('one organisation shows its name and no menu', () => {
  props([acme], acme);
  render(<OrgSwitcher />);
  expect(screen.getByText('Acme')).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('no organisation links to the organisations page', () => {
  props([], null);
  render(<OrgSwitcher />);
  expect(screen.getByRole('link', { name: 'Create or join an organisation' })).toHaveAttribute(
    'href',
    '/tenants/',
  );
});

test('several organisations: the menu marks the active one', async () => {
  props([acme, globex], globex);
  render(<OrgSwitcher surface="mobile" />);
  await userEvent.click(screen.getByRole('button', { name: /Organisation: Globex/ }));
  const items = await screen.findAllByRole('menuitemradio');
  expect(items.map((i) => i.textContent)).toEqual(['Acme', 'Globex']);
  expect(screen.getByRole('menuitemradio', { name: 'Globex' })).toBeChecked();
});

test.each([
  ['/dashboard/', '/dashboard/'],
  [undefined, '/tenants/'], // no signed-in home page: `/` would be the public landing page
])('choosing another organisation switches, then opens the home page (%s)', async (homeUrl, to) => {
  props([acme, globex], globex, { homeUrl });
  const assign = vi.fn();
  vi.stubGlobal('location', { ...window.location, assign });
  const fetchMock = vi
    .spyOn(globalThis, 'fetch')
    .mockResolvedValue(new Response(null, { status: 204 }));
  render(<OrgSwitcher />);
  await userEvent.click(screen.getByRole('button', { name: /Organisation: Globex/ }));
  await userEvent.click(await screen.findByRole('menuitemradio', { name: 'Acme' }));
  await waitFor(() => expect(assign).toHaveBeenCalledWith(to));
  const request = fetchMock.mock.calls[0][0] as Request;
  expect(request.url).toContain('/api/tenants/a/switch');
  expect(request.method).toBe('POST');
  vi.unstubAllGlobals();
});

test('every entry of the menu can be reached with the arrow keys', async () => {
  render(<OrgSwitcher />);
  screen.getByRole('button', { name: /Organisation: Globex/ }).focus();
  await userEvent.keyboard('{Enter}');
  await screen.findByRole('menu');
  await userEvent.keyboard('{End}');
  expect(screen.getByRole('menuitem', { name: 'Manage organisations' })).toHaveFocus();
});

test('a failed switch stays on the page', async () => {
  const assign = vi.fn();
  vi.stubGlobal('location', { ...window.location, assign });
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    Response.json({ detail: 'tenant_suspended' }, { status: 409 }),
  );
  render(<OrgSwitcher />);
  await userEvent.click(screen.getByRole('button', { name: /Organisation: Globex/ }));
  await userEvent.click(await screen.findByRole('menuitemradio', { name: 'Acme' }));
  await waitFor(() => expect(screen.getByRole('button', { name: /Globex/ })).toBeEnabled());
  expect(assign).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
});

function Dirty() {
  useLeaveGuard(true, 'page message', useRef(false));
  return null;
}

test('unsaved work: asks before the switch, and "Stay" sends nothing', async () => {
  const assign = vi.fn();
  vi.stubGlobal('location', { ...window.location, assign });
  const fetchMock = vi
    .spyOn(globalThis, 'fetch')
    .mockResolvedValue(new Response(null, { status: 204 }));
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(
    <>
      <Dirty />
      <OrgSwitcher />
    </>,
  );
  async function pickAcme() {
    await userEvent.click(screen.getByRole('button', { name: /Organisation: Globex/ }));
    await userEvent.click(await screen.findByRole('menuitemradio', { name: 'Acme' }));
  }

  await pickAcme();
  expect(confirm).toHaveBeenCalledWith('Discard and switch?');
  expect(fetchMock).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: /Organisation: Globex/ })).toBeEnabled();

  await pickAcme();
  await waitFor(() => expect(assign).toHaveBeenCalled());
  expect(screen.getByRole('button', { name: /Organisation: Globex/ })).toBeDisabled();
  // Restored from the back/forward cache: usable again.
  act(() => void window.dispatchEvent(new Event('pagehide')));
  expect(screen.getByRole('button', { name: /Organisation: Globex/ })).toBeEnabled();
  vi.unstubAllGlobals();
});
