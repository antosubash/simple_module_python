import { configureI18n, keys } from '@simple-module-py/i18n';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { toast } from 'sonner';
import { afterEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });
const { post, get } = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }));
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  router: { post, get },
  usePage: () => ({ props: {} }),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

import Admin from '../sharing/pages/Admin';

const props: ComponentProps<typeof Admin> = {
  shares: [
    {
      id: 'share-1',
      resource_type: 'notes.note',
      resource_id: 'note-1',
      subject_type: 'user',
      subject_id: 'friend',
      subject_label: 'Friend',
      role: 'view',
      granted_by: 'owner',
      granted_by_label: 'Owner',
      expires_at: null,
      expired: false,
      created_at: null,
    },
  ],
  total: 21,
  page: 2,
  per_page: 10,
  can_revoke: true,
  tenant_required: false,
};

afterEach(() => vi.clearAllMocks());

describe('sharing Admin', () => {
  it('handles custom role ids, read-only view, unbound tenant, and empty list', () => {
    const { rerender } = render(
      <Admin
        {...props}
        can_revoke={false}
        shares={[{ ...props.shares[0], role: 'collection_manager' }]}
      />,
    );
    expect(screen.getByText('collection_manager')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: keys.sharing.list.revoke })).toBeNull();

    rerender(<Admin {...props} tenant_required />);
    expect(screen.getByText(keys.sharing.admin.tenant_required)).toBeInTheDocument();
    expect(screen.queryByText('Friend')).toBeNull();

    rerender(<Admin {...props} shares={[]} total={0} page={1} />);
    expect(screen.getByText(keys.sharing.list.empty_title)).toBeInTheDocument();
  });

  it('paginates within bounds', () => {
    const { rerender } = render(<Admin {...props} />);
    fireEvent.click(screen.getByRole('button', { name: keys.ui.pagination.next }));
    expect(get).toHaveBeenCalledWith('/admin/sharing/', { page: 3 }, { preserveScroll: true });
    rerender(<Admin {...props} page={1} />);
    expect(screen.getByRole('button', { name: keys.ui.pagination.previous })).toBeDisabled();
    rerender(<Admin {...props} page={3} />);
    expect(screen.getByRole('button', { name: keys.ui.pagination.next })).toBeDisabled();
  });

  it('confirms revoke, clears pending state, and toasts failures', async () => {
    render(<Admin {...props} />);
    fireEvent.click(screen.getByRole('button', { name: keys.sharing.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: keys.sharing.revoke.cancel }));
    await waitFor(() => expect(screen.queryByText(keys.sharing.revoke.description)).toBeNull());
    expect(post).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: keys.sharing.list.revoke }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', {
        name: keys.sharing.revoke.confirm,
      }),
    );
    expect(post).toHaveBeenCalledWith(
      '/admin/sharing/share-1/revoke',
      {},
      expect.objectContaining({ preserveScroll: true, onFinish: expect.any(Function) }),
    );
    act(() => {
      post.mock.calls[0][2].onError({});
      post.mock.calls[0][2].onFinish();
    });
    expect(toast.error).toHaveBeenCalledWith('sharing.revoke.failed');
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
  });
});
