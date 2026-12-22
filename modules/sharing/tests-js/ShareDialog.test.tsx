import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ShareDialog } from '../sharing/ui';

configureI18n({ locale: 'en', messages: {} });
let held: boolean;
let grantedBody: unknown;
let mutationGate: Promise<void> | undefined;
beforeEach(() => {
  mutationGate = undefined;
  held = false;
  grantedBody = null;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      if (request.method === 'POST') {
        await mutationGate;
        held = true;
        grantedBody = await request.json();
      }
      if (request.method === 'DELETE') {
        held = false;
        return new Response(null, { status: 204 });
      }
      if (request.url.includes('/candidates'))
        return Response.json([{ id: 'friend', display_name: 'Friend', email: 'friend@test' }]);
      const share = {
        id: 'share',
        resource_type: 'notes.note',
        resource_id: 'note',
        subject_type: 'user',
        subject_id: 'friend',
        subject_label: 'Friend',
        role: 'reviewer',
        granted_by: 'owner',
        granted_by_label: null,
        expires_at: null,
        expired: false,
        created_at: null,
      };
      return Response.json(request.method === 'POST' ? share : held ? [share] : []);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

it('renders, searches, grants a custom role and revokes it', async () => {
  render(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      roles={[{ value: 'reviewer', label: 'Reviewer' }]}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: keys.sharing.dialog.button }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText(keys.sharing.dialog.title)).toBeInTheDocument();
  await waitFor(() =>
    expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeInTheDocument(),
  );
  fireEvent.change(within(dialog).getByLabelText(keys.sharing.dialog.search_label), {
    target: { value: 'friend' },
  });
  fireEvent.click(await within(dialog).findByRole('button', { name: keys.sharing.dialog.grant }));
  await waitFor(() =>
    expect(within(dialog).queryByRole('button', { name: keys.sharing.dialog.grant })).toBeNull(),
  );
  expect(within(dialog).getAllByText('Reviewer').length).toBeGreaterThan(0);
  expect(grantedBody).toMatchObject({ subject_id: 'friend', role: 'reviewer' });
  fireEvent.click(within(dialog).getByRole('button', { name: keys.sharing.dialog.revoke_for }));
  await waitFor(() =>
    expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeInTheDocument(),
  );
});

it('keeps pending grants visible through dismissal attempts and reopening', async () => {
  let finish!: () => void;
  mutationGate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  render(<ShareDialog resourceType="notes.note" resourceId="note" />);
  const trigger = screen.getByRole('button', { name: keys.sharing.dialog.button });
  fireEvent.click(trigger);
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeVisible());
  fireEvent.change(within(dialog).getByLabelText(keys.sharing.dialog.search_label), {
    target: { value: 'friend' },
  });
  fireEvent.click(await within(dialog).findByRole('button', { name: keys.sharing.dialog.grant }));
  const close = within(dialog).getByRole('button', { name: keys.sharing.dialog.close });
  expect(close).toBeDisabled();
  fireEvent.click(close);
  fireEvent.keyDown(dialog, { key: 'Escape' });
  const overlay = document.querySelector('[data-slot="dialog-overlay"]');
  if (!overlay) throw new Error('Missing dialog overlay');
  fireEvent.pointerDown(overlay, { button: 0, ctrlKey: false });
  expect(screen.getByRole('dialog')).toBeVisible();
  finish();
  await waitFor(() => expect(close).toBeEnabled());
  expect(within(dialog).getByText('Friend')).toBeVisible();
  fireEvent.click(close);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  fireEvent.click(trigger);
  expect(await screen.findByText('Friend')).toBeVisible();
  expect(screen.queryByText(keys.sharing.dialog.none)).toBeNull();
});

it('notifies onOpenChange in uncontrolled mode with the default trigger', async () => {
  const onOpenChange = vi.fn();
  render(<ShareDialog resourceType="notes.note" resourceId="note" onOpenChange={onOpenChange} />);

  fireEvent.click(screen.getByRole('button', { name: keys.sharing.dialog.button }));
  const dialog = await screen.findByRole('dialog');
  expect(onOpenChange).toHaveBeenCalledWith(true);

  await waitFor(() =>
    expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeInTheDocument(),
  );
  fireEvent.click(within(dialog).getByRole('button', { name: keys.sharing.dialog.close }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(onOpenChange).toHaveBeenLastCalledWith(false);
});

it('supports controlled open/onOpenChange and loads shares on false -> true transition', async () => {
  held = true;
  const onOpenChange = vi.fn();
  const { rerender } = render(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      open={false}
      onOpenChange={onOpenChange}
      trigger={null}
    />,
  );

  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('button', { name: keys.sharing.dialog.button })).toBeNull();
  expect(fetch).not.toHaveBeenCalled();

  rerender(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      open={true}
      onOpenChange={onOpenChange}
      trigger={null}
    />,
  );

  const dialog = await screen.findByRole('dialog');
  expect(await within(dialog).findByText('Friend')).toBeVisible();

  fireEvent.click(within(dialog).getByRole('button', { name: keys.sharing.dialog.close }));
  expect(onOpenChange).toHaveBeenCalledWith(false);
  // Controlled: stays open until parent updates `open`.
  expect(screen.getByRole('dialog')).toBeVisible();

  rerender(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      open={false}
      onOpenChange={onOpenChange}
      trigger={null}
    />,
  );
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('blocks controlled onOpenChange(false) while a grant is pending', async () => {
  let finish!: () => void;
  mutationGate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const onOpenChange = vi.fn();
  render(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      open={true}
      onOpenChange={onOpenChange}
      trigger={null}
    />,
  );

  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeVisible());
  fireEvent.change(within(dialog).getByLabelText(keys.sharing.dialog.search_label), {
    target: { value: 'friend' },
  });
  fireEvent.click(await within(dialog).findByRole('button', { name: keys.sharing.dialog.grant }));

  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(onOpenChange).not.toHaveBeenCalledWith(false);

  finish();
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: keys.sharing.dialog.close })).toBeEnabled(),
  );
  fireEvent.click(within(dialog).getByRole('button', { name: keys.sharing.dialog.close }));
  expect(onOpenChange).toHaveBeenCalledWith(false);
});

it('renders a custom trigger element without nesting buttons and opens the dialog', async () => {
  render(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      trigger={<button type="button">Manage access</button>}
    />,
  );

  expect(screen.queryByRole('button', { name: keys.sharing.dialog.button })).toBeNull();
  const trigger = screen.getByRole('button', { name: 'Manage access' });
  expect(trigger.querySelector('button')).toBeNull();

  fireEvent.click(trigger);
  expect(await screen.findByRole('dialog')).toBeVisible();
});

it('wraps plain-text and non-interactive custom triggers in a native button', async () => {
  const { rerender } = render(
    <ShareDialog resourceType="notes.note" resourceId="note" trigger="Share item" />,
  );

  fireEvent.click(screen.getByRole('button', { name: 'Share item' }));
  expect(await screen.findByRole('dialog')).toBeVisible();

  rerender(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note-2"
      trigger={<span>Share via span</span>}
    />,
  );
  const button = screen.getByRole('button', { name: 'Share via span' });
  expect(button.tagName).toBe('BUTTON');
  fireEvent.click(button);
  expect(await screen.findByRole('dialog')).toBeVisible();
});

it('restores focus to the external control when closing a triggerless dialog with Escape', async () => {
  function Host() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Row share action
        </button>
        <ShareDialog
          resourceType="notes.note"
          resourceId="note"
          open={open}
          onOpenChange={setOpen}
          trigger={null}
        />
      </>
    );
  }

  render(<Host />);
  const external = screen.getByRole('button', { name: 'Row share action' });
  external.focus();
  expect(external).toHaveFocus();
  fireEvent.click(external);

  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeVisible());
  fireEvent.keyDown(dialog, { key: 'Escape' });

  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(external).toHaveFocus();
});

it('names the resource in the trigger, title and description', async () => {
  configureI18n({
    locale: 'en',
    messages: {
      'sharing.dialog.button': 'Share',
      'sharing.dialog.button_for': 'Share {name}',
      'sharing.dialog.title_for': 'Share “{name}”',
      'sharing.dialog.description_for': 'Give other people access to “{name}”.',
    },
  });
  render(<ShareDialog resourceType="notes.note" resourceId="note" resourceLabel="Pilot project" />);
  fireEvent.click(screen.getByRole('button', { name: 'Share Pilot project' }));
  expect(await screen.findByRole('heading', { name: 'Share “Pilot project”' })).toBeTruthy();
  expect(screen.getByText('Give other people access to “Pilot project”.')).toBeTruthy();
  configureI18n({ locale: 'en', messages: {} });
});
