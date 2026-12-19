import { router } from '@inertiajs/react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { CommandPalette } from './CommandPalette';

vi.mock('@inertiajs/react', () => ({ router: { visit: vi.fn(), post: vi.fn() } }));
vi.mock('@simple-module-py/i18n', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@simple-module-py/i18n')>()),
  useT: () => ({ t: (k: string) => (k === 'ui.nav_groups.account' ? 'Account' : k) }),
}));

beforeAll(() => {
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

describe('CommandPalette', () => {
  it.each(['Escape', 'Close', 'overlay', 'Control+k'])(
    'restores Search after %s',
    async (dismiss) => {
      const { user, search } = setup();
      await user.tab();
      await user.tab();
      expect(search).toHaveFocus();
      await user.keyboard('{Enter}');
      expect(screen.getByRole('combobox')).toHaveFocus();

      if (dismiss === 'Close')
        await user.click(screen.getByRole('button', { name: 'ui.actions.close' }));
      else if (dismiss === 'overlay')
        await user.click(document.querySelector('[data-slot="dialog-overlay"]') as Element);
      else if (dismiss === 'Escape') await user.keyboard('{Escape}');
      else await user.keyboard('{Control>}k{/Control}');

      await expectClosedWithFocus(search);
      await user.tab();
      expect(screen.getByRole('button', { name: 'After' })).toHaveFocus();
    },
  );

  it('restores opener on Meta+k, ignores shifted/alt shortcuts, and skips disconnected/unmounted opener', async () => {
    const { user, container, rerender } = setup();
    for (const mod of [
      { ctrlKey: true, shiftKey: true },
      { metaKey: true, shiftKey: true },
      { ctrlKey: true, altKey: true },
    ]) {
      fireEvent.keyDown(document, { key: 'K', ...mod });
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    }
    const before = screen.getByRole('button', { name: 'Before' });
    before.focus();
    await user.keyboard('{Meta>}k{/Meta}');
    await user.keyboard('{Escape}');
    await expectClosedWithFocus(before);

    await user.keyboard('{Control>}k{/Control}');
    const restore = vi.spyOn(before, 'focus');
    before.remove();
    await user.keyboard('{Escape}');
    await expectClosedWithFocus(document.body);
    expect(restore).not.toHaveBeenCalled();
    container.prepend(before);

    before.focus();
    await user.keyboard('{Control>}k{/Control}');
    restore.mockClear();
    rerender(<button type="button">Before</button>);
    await act(() => new Promise((r) => setTimeout(r, 10)));
    expect(restore).not.toHaveBeenCalled();
    restore.mockRestore();
  });

  it.each(['Dashboard', 'Logout'])('does not restore focus after selecting %s', async (label) => {
    const { user, search } = setup();
    await user.click(search);
    const restore = vi.spyOn(search, 'focus');
    await user.click(screen.getByRole('option', { name: label }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await act(() => new Promise((r) => setTimeout(r, 10)));
    expect(restore).not.toHaveBeenCalled();
    expect(label === 'Logout' ? router.post : router.visit).toHaveBeenCalledWith(
      label === 'Logout' ? '/logout' : '/dashboard',
    );
    restore.mockRestore();
  });

  it('navigates duplicate child labels and ranks exact matches without fuzzy leakage', async () => {
    const { unmount } = render(
      <CommandPalette
        navItems={[
          {
            label: 'Mail',
            url: '/mail',
            icon: 'mail',
            group: 'Eng',
            children: [{ key: 'm.s', label: 'Settings', url: '/mail/settings', icon: 'settings' }],
          },
          {
            label: 'Events',
            url: '/events',
            icon: 'calendar',
            group: 'Eng',
            children: [
              { key: 'e.s', label: 'Settings', url: '/events/settings', icon: 'settings' },
            ],
          },
        ]}
        accountItems={[]}
      />,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /trigger/ }));
    expect(screen.getByRole('group', { name: 'Eng' })).toHaveTextContent('Settings');
    await user.type(screen.getByRole('combobox'), 'Settings');
    await user.keyboard('{ArrowDown}{Enter}');
    expect(router.visit).toHaveBeenCalledWith('/events/settings');
    unmount();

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
          { label: 'Organisation settings', url: '/org', icon: 'settings', group: 'Org' },
          { label: 'Settings overview', url: '/overview', icon: 'settings', group: 'System' },
          { label: 'Resettings', url: '/reset', icon: 'settings', group: 'Other' },
          { label: 'Settings', url: '/settings', icon: 'settings', group: 'System' },
          { label: 'Users', url: '/users', icon: 'users', group: 'Access' },
          { label: 'Roles', url: '/roles', icon: 'users', group: 'Access' },
          { label: 'Reaccess', url: '/reaccess', icon: 'key', group: 'Other' },
        ]}
        accountItems={[{ label: 'API tokens', url: '/tokens', icon: 'key' }]}
      />,
    );
    await user.keyboard('{Control>}k{/Control}');
    const input = screen.getByRole('combobox');
    await user.type(input, 'Logs');
    expect(screen.getAllByRole('option')[0]).toHaveTextContent('Logs');
    await user.clear(input);
    await user.type(input, '  settings  ');
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Settings',
      'Settings overview',
      'Organisation settings',
      'Resettings',
    ]);
    expect(screen.getAllByRole('group')).toHaveLength(3);
    await user.clear(input);
    await user.type(input, 'acc');
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Users',
      'Roles',
      'API tokens',
    ]);
    await user.clear(input);
    await user.type(input, 'nonexistent');
    expect(screen.queryAllByRole('option')).toHaveLength(0);
  });
});
