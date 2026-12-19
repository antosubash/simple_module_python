import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { shouldInterceptNavigation } from '@simple-module-py/ui/lib/spa-links';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps } from 'react';
import { afterEach, describe, expect, it, test, vi } from 'vitest';

configureI18n({
  locale: 'en',
  messages: {
    'file_storage.browse.empty_title': 'No files yet',
    'file_storage.browse.no_match_title': 'No matching files',
    'file_storage.browse.clear_filters': 'Clear filters',
    'file_storage.browse.showing': 'Showing {from}–{to} of {total}',
    'file_storage.browse.selected_showing': '{count} selected · showing {from}–{to} of {total}',
    'file_storage.browse.previous': 'Previous',
    'file_storage.browse.next': 'Next',
    'file_storage.table.select_all': 'Select every file on this page',
    'file_storage.table.select_row': 'Select {name}',
    'file_storage.actions.download': 'Download',
    'file_storage.actions.make_public': 'Make public',
  },
});

const reload = vi.hoisted(() => vi.fn());
const state = vi.hoisted(() => ({ props: {} as Record<string, unknown> }));

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  router: { get: vi.fn(), reload, delete: vi.fn() },
  usePage: () => ({ props: state.props }),
}));
vi.mock('@simple-module-py/ui/hooks/use-permissions', () => ({
  usePermissions: () => ({ can: () => true }),
}));
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children?: unknown }) => <>{children as never}</>,
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

import { toast } from 'sonner';
import Browse from '../file_storage/pages/Browse';
import { FileTable } from '../file_storage/ui/components/FileTable';
import { SelectionFooter } from '../file_storage/ui/components/SelectionFooter';
import { useFileActions } from '../file_storage/ui/hooks/use-file-actions';
import type { StoredFile } from '../file_storage/ui/utils/types';

const BASE_BROWSE: ComponentProps<typeof Browse> = {
  files: [],
  pagination: { page: 1, perPage: 20, total: 0 },
  content_types: [],
  uploaders: [],
  backend: 'filesystem',
  used_bytes: 0,
  max_upload_bytes: 10_485_760,
  filters: { q: '', content_type: '', uploaded_by: '' },
};

function renderBrowse(overrides: Partial<ComponentProps<typeof Browse>> = {}) {
  const props = { ...BASE_BROWSE, ...overrides };
  state.props = props;
  render(<Browse {...props} />);
}

const FILES: StoredFile[] = [
  {
    id: 'f1',
    filename: 'quarterly.pdf',
    content_type: 'application/pdf',
    size_bytes: 2048,
    uploaded_by_label: 'admin',
    created_at: '2026-09-03T10:00:00Z',
  } as StoredFile,
];

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('Browse empty states & SelectionFooter', () => {
  test('distinguishes empty bucket, filtered-empty, and page past end', () => {
    renderBrowse();
    expect(screen.getByText('No files yet')).toBeInTheDocument();
    expect(screen.getByText('Showing 0–0 of 0')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    cleanup();

    renderBrowse({ filters: { q: 'invoice', content_type: '', uploaded_by: '' } });
    expect(screen.getByText('No matching files')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
    cleanup();

    renderBrowse({ files: [], pagination: { page: 9, perPage: 20, total: 45 } });
    expect(screen.queryByText('No files yet')).not.toBeInTheDocument();
    expect(screen.queryByText('No matching files')).not.toBeInTheDocument();
  });

  test('SelectionFooter computes ranges, selection count, and pager bounds', async () => {
    const user = userEvent.setup();
    const onGo = vi.fn();
    const { rerender } = render(
      <SelectionFooter
        pagination={{ page: 1, perPage: 20, total: 45 }}
        selectedCount={3}
        onGo={onGo}
      />,
    );
    expect(screen.getByText('3 selected · showing 1–20 of 45')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();

    rerender(
      <SelectionFooter
        pagination={{ page: 2, perPage: 20, total: 45 }}
        selectedCount={0}
        onGo={onGo}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'Previous' }));
    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(onGo).toHaveBeenNthCalledWith(1, 1);
    expect(onGo).toHaveBeenNthCalledWith(2, 3);

    rerender(
      <SelectionFooter
        pagination={{ page: 3, perPage: 20, total: 45 }}
        selectedCount={0}
        onGo={onGo}
      />,
    );
    expect(screen.getByText('Showing 41–45 of 45')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
  });
});

describe('FileTable & useFileActions', () => {
  test('renders accessible checkboxes, visibility toggle, and native download link', () => {
    const onTogglePublic = vi.fn();
    const { rerender } = render(
      <FileTable
        files={FILES}
        selectedIds={[]}
        canDelete
        canPublish
        onTogglePublic={onTogglePublic}
        onToggleRow={vi.fn()}
        onToggleAll={vi.fn()}
        empty={null}
      />,
    );
    expect(
      screen.getByRole('checkbox', { name: 'Select every file on this page' }),
    ).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: /quarterly\.pdf/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Make public' }));
    expect(onTogglePublic).toHaveBeenCalledWith(FILES[0]);

    const link = screen.getByRole<HTMLAnchorElement>('link', { name: 'Download' });
    expect(link.getAttribute('href')).toBe('/api/file-storage/files/f1/download');
    expect(shouldInterceptNavigation(link, new URL('http://localhost:3000/files'))).toBe(false);

    rerender(
      <FileTable
        files={FILES}
        selectedIds={['f1']}
        canDelete
        canPublish
        onTogglePublic={onTogglePublic}
        onToggleRow={vi.fn()}
        onToggleAll={vi.fn()}
        empty={null}
      />,
    );
    expect(screen.getByRole('checkbox', { name: 'Select every file on this page' })).toBeChecked();
  });

  it('useFileActions handles visibility toggle and full/partial/failed bulk delete', async () => {
    const sampleFiles = [
      { id: 'a', filename: 'a.txt', public: false },
      { id: 'b', filename: 'b.txt', public: true },
    ] as StoredFile[];
    const stub = (status: number, body: unknown) => {
      const m = vi.fn(async () => new Response(JSON.stringify(body), { status }));
      vi.stubGlobal('fetch', m);
      return m;
    };

    const clearSelection = vi.fn();
    const { result } = renderHook(() =>
      useFileActions({ files: sampleFiles, selectedIds: ['a', 'b'], clearSelection }),
    );

    const okMock = stub(200, {});
    await act(() => result.current.togglePublic(sampleFiles[0]));
    expect((okMock.mock.calls[0] as [Request])[0].method).toBe('PATCH');
    expect(toast.success).toHaveBeenCalledWith(keys.file_storage.toasts.made_public);
    expect(reload).toHaveBeenCalledTimes(1);

    stub(403, { detail: 'no' });
    await act(() => result.current.togglePublic(sampleFiles[0]));
    expect(toast.error).toHaveBeenCalledWith(keys.file_storage.toasts.visibility_failed);

    stub(200, { deleted: 2, ids: ['a', 'b'] });
    await act(() => result.current.deleteSelected());
    expect(clearSelection).toHaveBeenCalledTimes(1);

    stub(200, { deleted: 1, ids: ['a'] });
    await act(() => result.current.deleteSelected());
    expect(toast.success).toHaveBeenCalledWith(keys.file_storage.toasts.deleted_partial);

    clearSelection.mockClear();
    stub(500, null);
    await act(() => result.current.deleteSelected());
    expect(toast.error).toHaveBeenCalledWith(keys.file_storage.toasts.delete_failed);
    expect(clearSelection).not.toHaveBeenCalled();
  });
});
