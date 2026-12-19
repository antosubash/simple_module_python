import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import catalog from '../background_tasks/locales/en.json';

configureI18n({
  locale: 'en',
  messages: {
    [keys.background_tasks.detail.attempt]: catalog.detail.attempt,
    [keys.background_tasks.detail.description]: catalog.detail.description,
  },
});

const state = vi.hoisted(() => ({ props: {} as Record<string, unknown> }));
const reload = vi.hoisted(() => vi.fn());
const visit = vi.hoisted(() => vi.fn());

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { reload, get: vi.fn(), visit },
  usePage: () => ({ props: state.props }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import Detail from '../background_tasks/pages/Detail';
import Index from '../background_tasks/pages/Index';
import { LogsPanel } from '../background_tasks/ui/components/LogsPanel';
import type { TaskDetail } from '../background_tasks/ui/utils/constants';
import { requestsOf, stubFetch } from './stub-fetch';

const rd = keys.background_tasks.retry_dialog;
const ra = keys.background_tasks.retry_all_dialog;
const RELOAD = { only: ['executions', 'pagination', 'status_counts', 'queues'] };

const makeExec = (over: Partial<TaskDetail> = {}): TaskDetail => ({
  id: 'e1',
  celery_task_id: 'c1',
  task_name: 'demo.task',
  status: 'failed',
  queue: 'default',
  tenant_id: null,
  args: [],
  kwargs: {},
  result: null,
  traceback: 'Traceback (most recent call last)',
  exception_type: 'ValueError',
  worker: null,
  retries: 0,
  retried_from_id: null,
  owner_user_id: null,
  progress_current: null,
  progress_total: null,
  progress_message: null,
  progress_phase: null,
  queued_at: '2026-01-01T00:00:00Z',
  started_at: null,
  finished_at: null,
  heartbeat_at: null,
  ...over,
});

function indexProps(
  over: Partial<ComponentProps<typeof Index>> = {},
  permissions = ['background_tasks.manage'],
) {
  const props: ComponentProps<typeof Index> = {
    executions: [makeExec()],
    pagination: { page: 1, per_page: 20, total: 1 },
    filters: { status: '', task_name: '', queue: '', tenant: '' },
    status_counts: { failed: 1 },
    queues: ['default'],
    tenant_ids: [],
    platform_tenant_value: '__platform__',
    worker_presence: null,
    has_executions: true,
    ...over,
  };
  state.props = { ...props, auth: { permissions } };
  return props;
}

function detailProps(over: Partial<TaskDetail> = {}, permissions = ['background_tasks.manage']) {
  const props: ComponentProps<typeof Detail> = {
    execution: makeExec({ args: [1, 'two'], kwargs: { flag: true }, retries: 2, ...over }),
  };
  state.props = { ...props, auth: { permissions } };
  return props;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('background_tasks Index page', () => {
  it('transitions from checking-workers to no-workers and gates retry on manage permission', () => {
    const empty = {
      executions: [],
      pagination: { page: 1, per_page: 20, total: 0 },
      has_executions: false,
    };
    const { rerender } = render(
      <Index {...indexProps({ ...empty, worker_presence: undefined })} />,
    );
    expect(screen.getByText(keys.background_tasks.tasks_empty.checking_title)).toBeInTheDocument();
    rerender(
      <Index
        {...indexProps({ ...empty, worker_presence: { broker_reachable: true, worker_count: 0 } })}
      />,
    );
    expect(
      screen.getByText(keys.background_tasks.tasks_empty.no_workers_title),
    ).toBeInTheDocument();
    cleanup();

    render(<Index {...indexProps({}, [])} />);
    expect(screen.queryByRole('button', { name: keys.background_tasks.table.retry })).toBeNull();
    expect(
      screen.queryByRole('button', { name: keys.background_tasks.index.retry_all_button }),
    ).toBeNull();
  });

  it('confirms single retry, reloads on success, and toasts errors', async () => {
    const fetchMock = stubFetch(200, { id: 'e2' });
    render(<Index {...indexProps()} />);
    fireEvent.click(screen.getByRole('button', { name: keys.background_tasks.table.retry }));
    expect(await screen.findByText(rd.no_args)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(await screen.findByRole('button', { name: rd.confirm }));
    await waitFor(() => expect(reload).toHaveBeenCalledWith(RELOAD));
    expect(requestsOf(fetchMock)).toContainEqual({
      url: '/api/background_tasks/admin/executions/e1/retry',
      method: 'POST',
    });

    cleanup();
    reload.mockClear();
    stubFetch(500, { detail: 'Broker down' });
    render(<Index {...indexProps()} />);
    fireEvent.click(screen.getByRole('button', { name: keys.background_tasks.table.retry }));
    fireEvent.click(await screen.findByRole('button', { name: rd.confirm }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Broker down'));
    expect(reload).not.toHaveBeenCalled();
  });

  it('retry-all posts active filters and reports remaining backlog', async () => {
    const fetchMock = stubFetch(200, { queued: 2, remaining: 7 });
    render(
      <Index
        {...indexProps({
          filters: { status: 'failed', task_name: 'demo', queue: 'default', tenant: '' },
        })}
      />,
    );
    fireEvent.click(
      screen.getByRole('button', { name: keys.background_tasks.index.retry_all_button }),
    );
    fireEvent.click(await screen.findByRole('button', { name: ra.confirm }));
    await waitFor(() => expect(reload).toHaveBeenCalledWith(RELOAD));
    expect(requestsOf(fetchMock)).toContainEqual({
      url: '/api/background_tasks/admin/executions/retry-failed?status=failed&q=demo&queue=default',
      method: 'POST',
    });
    expect(toast.success).toHaveBeenCalledWith(
      keys.background_tasks.toasts.bulk_retried,
      expect.objectContaining({ description: keys.background_tasks.toasts.bulk_remaining }),
    );
  });
});

describe('background_tasks Detail page & LogsPanel', () => {
  it('renders task metadata, attempt, conditional progressbar, and permission/status gating', () => {
    const { rerender } = render(<Detail {...detailProps()} />);
    expect(screen.getByText('Traceback (most recent call last)')).toBeInTheDocument();
    expect(screen.getByText('execution e1 · attempt 3')).toBeInTheDocument();
    expect(screen.queryByTestId('task-progress')).toBeNull();

    rerender(
      <Detail
        {...detailProps({
          progress_current: 3,
          progress_total: 10,
          progress_message: 'copying rows',
        })}
      />,
    );
    expect(screen.getByTestId('task-progress')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '30');

    rerender(<Detail {...detailProps({ status: 'success' })} />);
    expect(
      screen.queryByRole('button', { name: keys.background_tasks.detail.retry_button }),
    ).toBeNull();
  });

  it('confirms payload before retrying, navigates on success, and toasts 409 conflict', async () => {
    const fetchMock = stubFetch(200, { id: 'e2' });
    render(<Detail {...detailProps()} />);
    fireEvent.click(
      screen.getAllByRole('button', { name: keys.background_tasks.detail.retry_button })[0],
    );
    expect(await screen.findByText(rd.args_label, { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: rd.confirm }));
    await waitFor(() => expect(visit).toHaveBeenCalledWith('/admin/background-tasks/e2'));
    expect(requestsOf(fetchMock)).toContainEqual({
      url: '/api/background_tasks/admin/executions/e1/retry',
      method: 'POST',
    });

    cleanup();
    visit.mockClear();
    stubFetch(409, { detail: 'Already retried' });
    render(<Detail {...detailProps()} />);
    fireEvent.click(
      screen.getAllByRole('button', { name: keys.background_tasks.detail.retry_button })[0],
    );
    fireEvent.click(await screen.findByRole('button', { name: rd.confirm }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Already retried'));
    expect(visit).not.toHaveBeenCalled();
  });

  it('LogsPanel fetches log lines, refetches by level, and shows empty state', async () => {
    const fetchMock = stubFetch(200, {
      items: [
        {
          id: '1',
          ts: '2026-01-01T00:00:00Z',
          level: 20,
          level_name: 'INFO',
          logger: 'demo',
          message: 'copied 3 rows',
          task_id: 'c1',
          job_id: null,
          tenant_id: null,
          correlation_id: null,
        },
      ],
      total: 1,
      page: 1,
      per_page: 50,
    });
    render(<LogsPanel executionId="e1" />);
    expect(await screen.findByText('copied 3 rows')).toBeInTheDocument();
    fireEvent.change(
      screen.getByRole('combobox', { name: keys.background_tasks.logs.level_label }),
      { target: { value: 'ERROR' } },
    );
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(requestsOf(fetchMock)[1].url).toContain('level=ERROR');

    cleanup();
    stubFetch(200, { items: [], total: 0, page: 1, per_page: 50 });
    render(<LogsPanel executionId="e1" />);
    expect(await screen.findByText(keys.background_tasks.logs.empty_title)).toBeInTheDocument();
  });
});
