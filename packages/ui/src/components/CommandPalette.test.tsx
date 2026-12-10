import { router } from '@inertiajs/react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { CommandPalette } from './CommandPalette';

vi.mock('@inertiajs/react', () => ({ router: { visit: vi.fn(), post: vi.fn() } }));
vi.mock('@simple-module-py/i18n', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@simple-module-py/i18n')>()),
  useT: () => ({ t: (key: string) => (key === 'ui.nav_groups.account' ? 'Account' : key) }),
}));

beforeAll(() => {
  // cmdk scrolls the selected result; jsdom has no layout or scrollIntoView.
  HTMLElement.prototype.scrollIntoView = vi.fn();
});
afterEach(() => vi.resetAllMocks());

function setup() {
  const view = render(
    <>
      <button type="button">Before</button>
      <CommandPalette
        navItems={[{ label: 'Dashboard', url: '/dashboard', icon: 'grid' }]}
        accountItems={[{ label: 'Logout', url: '/logout', icon: 'log-out', method: 'post' }]}
      />
      <button type="button">After</button>
    </>,
  );
  return {
    ...view,
    user: userEvent.setup(),
    search: screen.getByRole('button', { name: /trigger/ }),
  };
}

async function expectClosedWithFocus(target: HTMLElement) {
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  await waitFor(() => expect(target).toHaveFocus());
}

describe('CommandPalette focus', () => {
  it.each(['Escape', 'Close', 'overlay', 'Control+k', 'Meta+k'])(
    'restores Search after dismissal with %s and continues tab order',
    async (dismiss) => {
      const { user, search } = setup();
      await user.tab();
      await user.tab();
      expect(search).toHaveFocus();
      await user.keyboard('{Enter}');
      expect(screen.getByRole('combobox')).toHaveFocus();

      if (dismiss === 'Close')
        await user.click(screen.getByRole('button', { name: 'ui.actions.close' }));
      else if (dismiss === 'overlay') {
        const overlay = document.querySelector('[data-slot="dialog-overlay"]');
        if (!overlay) throw new Error('Missing dialog overlay');
        await user.click(overlay);
      } else if (dismiss === 'Escape') await user.keyboard('{Escape}');
      else await user.keyboard(`{${dismiss.split('+')[0]}>}k{/${dismiss.split('+')[0]}}`);

      await expectClosedWithFocus(search);
      await user.tab();
      expect(screen.getByRole('button', { name: 'After' })).toHaveFocus();
    },
  );

  it.each(['Control', 'Meta'])(
    'restores the previous element after opening with %s+k',
    async (key) => {
      const { user } = setup();
      const before = screen.getByRole('button', { name: 'Before' });
      before.focus();
      await user.keyboard(`{${key}>}k{/${key}}`);
      expect(screen.getByRole('combobox')).toHaveFocus();
      await user.keyboard('{Escape}');
      await expectClosedWithFocus(before);
    },
  );

  it.each(['Dashboard', 'Logout'])('does not restore focus after selecting %s', async (label) => {
    const { user, search } = setup();
    await user.click(search);
    const restore = vi.spyOn(search, 'focus');
    await user.click(screen.getByRole('option', { name: label }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    // Radix schedules close autofocus after unmount.
    await act(() => new Promise((resolve) => setTimeout(resolve, 10)));
    expect(restore).not.toHaveBeenCalled();
    expect(label === 'Logout' ? router.post : router.visit).toHaveBeenCalledWith(
      label === 'Logout' ? '/logout' : '/dashboard',
    );
    restore.mockRestore();

    // A later dismissal must capture a fresh opener after navigation.
    await user.click(search);
    await user.keyboard('{Escape}');
    await expectClosedWithFocus(search);
  });

  it('ignores a disconnected opener', async () => {
    const { user, container } = setup();
    const before = screen.getByRole('button', { name: 'Before' });
    before.focus();
    await user.keyboard('{Control>}k{/Control}');
    const restore = vi.spyOn(before, 'focus');
    container.removeChild(before);
    await user.keyboard('{Escape}');
    await expectClosedWithFocus(document.body);
    expect(restore).not.toHaveBeenCalled();
    restore.mockRestore();
    container.prepend(before);
  });

  it('does not restore an external opener when the palette unmounts', async () => {
    const { user, rerender } = setup();
    const before = screen.getByRole('button', { name: 'Before' });
    before.focus();
    await user.keyboard('{Control>}k{/Control}');
    const restore = vi.spyOn(before, 'focus');
    rerender(<button type="button">Before</button>);
    await act(() => new Promise((resolve) => setTimeout(resolve, 10)));
    expect(before.isConnected).toBe(true);
    expect(restore).not.toHaveBeenCalled();
    restore.mockRestore();
    fireEvent.keyDown(document, { key: 'k', ctrlKey: true });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.each([
    ['Control+Shift+k', { ctrlKey: true, shiftKey: true }],
    ['Meta+Shift+k', { metaKey: true, shiftKey: true }],
    ['Control+Alt+k', { ctrlKey: true, altKey: true }],
  ])('leaves %s to other shortcuts (#1385)', (_name, modifiers) => {
    setup();
    fireEvent.keyDown(document, { key: 'K', ...modifiers });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

it('lists child entries under the parent group and navigates to them', async () => {
  render(
    <CommandPalette
      navItems={[
        {
          label: 'Campaigns',
          url: '/newsletter',
          icon: 'mail',
          group: 'Engagement',
          children: [{ label: 'Segments', url: '/newsletter/segments', icon: 'users' }],
        },
      ]}
      accountItems={[]}
    />,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /trigger/ }));
  expect(screen.getByRole('group', { name: 'Engagement' })).toHaveTextContent('Segments');
  await user.click(screen.getByRole('option', { name: 'Segments' }));
  expect(router.visit).toHaveBeenCalledWith('/newsletter/segments');
});

it('ranks Logs first without fuzzy-matching internal destination keys', async () => {
  render(
    <CommandPalette
      navItems={[
        {
          key: 'file_storage.files',
          label: 'Files',
          url: '/files',
          icon: 'file',
          group: 'Content',
        },
        { label: 'Logs', url: '/logs', icon: 'file', group: 'System' },
      ]}
      accountItems={[]}
    />,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /trigger/ }));
  await user.type(screen.getByRole('combobox'), 'Logs');
  const first = screen.getAllByRole('option')[0];
  expect(first).toHaveTextContent('Logs');
  expect(first).toHaveAttribute('aria-selected', 'true');
  await user.keyboard('{Enter}');
  expect(router.visit).toHaveBeenCalledWith('/logs');
});

it('lets keyboard users select the second child with the same label and group', async () => {
  render(
    <CommandPalette
      navItems={[
        {
          label: 'Mail',
          url: '/mail',
          icon: 'mail',
          group: 'Engagement',
          children: [
            { key: 'mail.settings', label: 'Settings', url: '/mail/settings', icon: 'settings' },
          ],
        },
        {
          label: 'Events',
          url: '/events',
          icon: 'calendar',
          group: 'Engagement',
          children: [
            {
              key: 'events.settings',
              label: 'Settings',
              url: '/events/settings',
              icon: 'settings',
            },
          ],
        },
      ]}
      accountItems={[]}
    />,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /trigger/ }));
  await user.type(screen.getByRole('combobox'), 'Settings');
  await user.keyboard('{ArrowDown}{Enter}');
  expect(router.visit).toHaveBeenCalledWith('/events/settings');
});

it.each([
  ['settings', ['Settings', 'Settings overview', 'Organisation settings', 'Resettings']],
  ['Access', ['Users', 'Roles']],
  ['acc', ['Users', 'Roles', 'API tokens']],
  ['  Branding  ', ['Branding']],
  ['brnd', ['Branding', 'Background tasks']],
])(
  'ranks and selects matches without fuzzy group leakage for "%s" (#1398)',
  async (query, expected) => {
    render(
      <CommandPalette
        navItems={[
          { label: 'Organisation settings', url: '/org', icon: 'settings', group: 'Organisation' },
          { label: 'Settings overview', url: '/overview', icon: 'settings', group: 'System' },
          { label: 'Resettings', url: '/reset', icon: 'settings', group: 'Other' },
          { label: 'Settings', url: '/settings', icon: 'settings', group: 'System' },
          { label: 'Users', url: '/users', icon: 'users', group: 'Access' },
          { label: 'Roles', url: '/roles', icon: 'users', group: 'Access' },
          { label: 'Reaccess', url: '/reaccess', icon: 'key', group: 'Other' },
          { label: 'Branding', url: '/branding', icon: 'settings', group: 'Appearance' },
          { label: 'Background tasks', url: '/tasks', icon: 'settings', group: 'System' },
        ]}
        accountItems={[{ label: 'API tokens', url: '/tokens', icon: 'key' }]}
      />,
    );
    const user = userEvent.setup();
    await user.keyboard('{Control>}k{/Control}');
    await user.type(screen.getByRole('combobox'), query);
    const options = screen.getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual(expected);
    expect(options[0]).toHaveAttribute('aria-selected', 'true');
  },
);

it('puts the group holding an exact label first and keeps groups together', async () => {
  render(
    <CommandPalette
      navItems={[
        { label: 'Settings', url: '/a', icon: 'settings', group: 'A' },
        { label: 'Settings overview', url: '/overview', icon: 'settings', group: 'A' },
        { label: 'Settings', url: '/b', icon: 'settings', group: 'B' },
      ]}
      accountItems={[]}
    />,
  );
  const user = userEvent.setup();
  await user.keyboard('{Control>}k{/Control}');
  await user.type(screen.getByRole('combobox'), 'Settings');
  expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
    'Settings',
    'Settings overview',
    'Settings',
  ]);
  expect(screen.getAllByRole('group')).toHaveLength(2);
  const input = screen.getByRole('combobox');
  await user.clear(input);
  expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
    'Settings',
    'Settings overview',
    'Settings',
  ]);
  await user.type(input, '   ');
  expect(screen.getAllByRole('option')).toHaveLength(3);
  await user.type(input, 'nonexistent');
  expect(screen.queryAllByRole('option')).toHaveLength(0);
  expect(screen.queryAllByRole('group')).toHaveLength(0);
  await user.clear(input);
  await user.type(input, '  Settings  ');
  await user.keyboard('{ArrowDown}{Enter}');
  expect(router.visit).toHaveBeenCalledWith('/overview');
});
