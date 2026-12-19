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
      if (request.url.includes('/subject-types')) {
        return Response.json([
          { subject_type: 'user', label_key: 'sharing.subjects.user' },
          { subject_type: 'tenant_role', label_key: 'sharing.subjects.tenant_role' },
        ]);
      }
      if (request.method === 'POST') {
        await mutationGate;
        held = true;
        grantedBody = await request.json();
        return Response.json({
          id: 'share',
          resource_type: 'notes.note',
          resource_id: 'note',
          subject_type: (grantedBody as { subject_type?: string })?.subject_type ?? 'user',
          subject_id: (grantedBody as { subject_id?: string })?.subject_id ?? 'friend',
          subject_label: 'Friend',
          role: 'reviewer',
          granted_by: 'owner',
          granted_by_label: null,
          expires_at: null,
          expired: false,
          created_at: null,
        });
      }
      if (request.method === 'DELETE') {
        held = false;
        return new Response(null, { status: 204 });
      }
      if (request.url.includes('/candidates')) {
        return Response.json(
          request.url.includes('tenant_role')
            ? [
                {
                  id: 'member',
                  display_name: 'tenant:member',
                  email: '',
                  subject_type: 'tenant_role',
                },
              ]
            : [{ id: 'friend', display_name: 'Friend', email: 'friend@test' }],
        );
      }
      return Response.json(
        held
          ? [
              {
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
              },
            ]
          : [],
      );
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

it('offers registered subject types and grants tenant roles', async () => {
  render(<ShareDialog resourceType="notes.note" resourceId="one" />);
  fireEvent.click(screen.getByRole('button', { name: keys.sharing.dialog.button }));
  const dialog = await screen.findByRole('dialog');
  const picker = await within(dialog).findByLabelText(keys.sharing.dialog.subject_type);
  expect(within(picker).getAllByRole('option')).toHaveLength(2);
  fireEvent.change(picker, { target: { value: 'tenant_role' } });
  fireEvent.change(within(dialog).getByLabelText(keys.sharing.dialog.search_label), {
    target: { value: 'member' },
  });
  expect(await within(dialog).findByText(keys.sharing.subjects.member)).toBeVisible();
  fireEvent.click(within(dialog).getByRole('button', { name: keys.sharing.dialog.grant }));
  await within(dialog).findByRole('button', { name: keys.sharing.dialog.revoke_for });
  expect(grantedBody).toMatchObject({ subject_type: 'tenant_role', subject_id: 'member' });
});

it('keeps pending grants visible through dismissal attempts and controlled close', async () => {
  let finish!: () => void;
  mutationGate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const onOpenChange = vi.fn();
  render(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      open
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
  const close = within(dialog).getByRole('button', { name: keys.sharing.dialog.close });
  expect(close).toBeDisabled();
  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(onOpenChange).not.toHaveBeenCalledWith(false);
  finish();
  await waitFor(() => expect(close).toBeEnabled());
  expect(within(dialog).getByText('Friend')).toBeVisible();
});

it('supports custom/wrapped triggers and restores focus on Escape', async () => {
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
  const { rerender } = render(
    <ShareDialog
      resourceType="notes.note"
      resourceId="note"
      trigger={<span>Share via span</span>}
    />,
  );
  expect(screen.getByRole('button', { name: 'Share via span' }).tagName).toBe('BUTTON');
  rerender(<Host />);
  const external = screen.getByRole('button', { name: 'Row share action' });
  external.focus();
  fireEvent.click(external);
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByText(keys.sharing.dialog.none)).toBeVisible());
  fireEvent.keyDown(dialog, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(external).toHaveFocus();
});
