import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

const state = vi.hoisted(() => ({ props: {} as Record<string, unknown> }));
const reload = vi.hoisted(() => vi.fn());
const get = vi.hoisted(() => vi.fn());

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { reload, get, visit: vi.fn() },
  usePage: () => ({ props: state.props }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import { api } from '../background_tasks/pages/api.generated';
import Outbox from '../background_tasks/pages/Outbox';
import Workers from '../background_tasks/pages/Workers';
import { WorkerHealthBanner } from '../background_tasks/ui/components/WorkerHealthBanner';
import type { WorkerSnapshot } from '../background_tasks/ui/utils/constants';
import type { OutboxMessage } from '../background_tasks/ui/utils/outbox';
import { requestsOf, stubFetch } from './stub-fetch';

const ob = keys.background_tasks.outbox;
const w = keys.background_tasks.workers;

const msg = (over: Partial<OutboxMessage> = {}): OutboxMessage => ({
  id: 'm1',
  event_key: 'orders.contracts.events.OrderPlaced',
  handler_name: 'billing.handlers.charge',
  tenant_id: null,
  status: 'dead',
  attempts: 5,
  next_attempt_at: '2026-01-01T00:00:00Z',
  locked_until: null,
  last_error: 'Boom\nTraceback...',
  created_at: '2026-01-01T00:00:00Z',
  delivered_at: null,
  ...over,
});

function outboxProps(
  over: Partial<ComponentProps<typeof Outbox>> = {},
  permissions = ['background_tasks.manage'],
) {
  const props: ComponentProps<typeof Outbox> = {
    messages: [msg()],
    counts: { pending: 2, running: 0, dead: 1 },
    pagination: { page: 1, per_page: 20, total: 1 },
    filters: { status: '' },
    ...over,
  };
  state.props = { ...props, auth: { permissions } };
  return props;
}

const workerBase = {
  broker_url_redacted: 'redis://localhost:6379/0',
  queues: ['default'],
  routes: [],
};
const workerSnapshot: WorkerSnapshot = {
  broker_reachable: true,
  polled_at: '2026-01-01T12:00:00Z',
  error: null,
  workers: [
    {
      hostname: 'celery@host-a',
      online: true,
      queues: ['default'],
      active_task_count: 0,
      pool_size: 4,
      total_processed: 10,
      software: null,
      uptime_seconds: 60,
    },
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe('background_tasks Outbox page', () => {
  it('renders short event names, empty state, and permission/status gating', () => {
    render(<Outbox {...outboxProps()} />);
    expect(screen.getByText('OrderPlaced')).toBeInTheDocument();
    expect(screen.getByText('Boom')).toBeInTheDocument();
    cleanup();

    render(
      <Outbox
        {...outboxProps({ messages: [], pagination: { page: 1, per_page: 20, total: 0 } })}
      />,
    );
    expect(screen.getByText(ob.empty_title)).toBeInTheDocument();
    cleanup();

    render(<Outbox {...outboxProps({}, [])} />);
    expect(screen.queryByRole('button', { name: ob.retry })).toBeNull();
    cleanup();

    render(
      <Outbox
        {...outboxProps({
          messages: [msg({ id: 'a', status: 'running' }), msg({ id: 'b', status: 'pending' })],
        })}
      />,
    );
    expect(screen.queryByRole('button', { name: ob.retry })).toBeNull();
    expect(screen.getAllByRole('button', { name: ob.discard })).toHaveLength(1);
  });

  it.each([
    [409, ob.conflict],
    [404, ob.gone],
    [500, ob.retry_failed],
  ] as const)('maps replay HTTP %s to %s', async (status, expected) => {
    stubFetch(status, { detail: 'English' });
    render(<Outbox {...outboxProps()} />);
    fireEvent.click(screen.getByRole('button', { name: ob.retry }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expected));
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('replays dead messages, confirms discard, and filters by status', async () => {
    const replayMock = stubFetch(200, { id: 'm1', status: 'pending' });
    render(<Outbox {...outboxProps()} />);
    fireEvent.click(screen.getByRole('button', { name: ob.retry }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(requestsOf(replayMock)).toContainEqual({
      url: '/api/background_tasks/admin/outbox/m1/retry',
      method: 'POST',
    });
    expect(toast.success).toHaveBeenCalledWith(ob.retried);

    cleanup();
    const delMock = stubFetch(204);
    render(<Outbox {...outboxProps()} />);
    fireEvent.click(screen.getByRole('button', { name: ob.discard }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', {
        name: keys.background_tasks.retry_dialog.cancel,
      }),
    );
    expect(delMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: ob.discard }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: ob.discard }),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(ob.discarded));
    expect(requestsOf(delMock)).toContainEqual({
      url: '/api/background_tasks/admin/outbox/m1',
      method: 'DELETE',
    });

    fireEvent.click(screen.getByRole('button', { name: new RegExp(ob.status_dead) }));
    expect(get).toHaveBeenCalledWith(
      '/admin/background-tasks/outbox',
      { status: 'dead' },
      expect.anything(),
    );
  });
});

describe('background_tasks Workers page & WorkerHealthBanner', () => {
  it('shows busy skeleton until deferred snapshot, recovers via Refresh, and ignores stale deferred props', async () => {
    const { rerender } = render(<Workers {...workerBase} />);
    expect(screen.getByRole('status', { name: w.checking_label })).toHaveAttribute(
      'aria-busy',
      'true',
    );
    rerender(<Workers {...workerBase} snapshot={workerSnapshot} />);
    expect(screen.getByText('celery@host-a')).toBeInTheDocument();
    cleanup();

    let resolve!: (value: { data: WorkerSnapshot; response: Response }) => void;
    vi.spyOn(api, 'GET').mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }) as never,
    );
    render(<Workers {...workerBase} />);
    const refresh = screen.getByRole('button', { name: w.refresh });
    fireEvent.click(refresh);
    expect(refresh).toBeDisabled();
    await act(async () => resolve({ data: workerSnapshot, response: new Response() }));
    expect(screen.getByText('celery@host-a')).toBeInTheDocument();
    expect(refresh).toBeEnabled();
    cleanup();

    const later = { ...workerSnapshot, polled_at: '2026-01-01T00:10:00Z', workers: [] };
    vi.spyOn(api, 'GET').mockResolvedValueOnce({ data: later, response: new Response() } as never);
    const staleView = render(<Workers {...workerBase} />);
    await act(async () => fireEvent.click(screen.getByRole('button', { name: w.refresh })));
    staleView.rerender(
      <Workers
        {...workerBase}
        snapshot={{ ...workerSnapshot, polled_at: '2026-01-01T00:00:00Z' }}
      />,
    );
    expect(screen.queryByText('celery@host-a')).toBeNull();
  });

  it('WorkerHealthBanner warns on unreachable broker, skips without backlog, aborts on unmount, and stays silent on error', async () => {
    const snap = (broker_reachable: boolean) => ({
      broker_reachable,
      polled_at: '2026-01-01T00:00:00Z',
      workers: [],
      error: null,
    });
    const noBacklog = stubFetch(200, snap(true));
    render(<WorkerHealthBanner backlog={0} />);
    expect(noBacklog).not.toHaveBeenCalled();
    cleanup();

    const warnMock = stubFetch(200, snap(false));
    render(<WorkerHealthBanner backlog={3} />);
    expect(
      await screen.findByText(keys.background_tasks.worker_health.broker_unreachable_title),
    ).toBeInTheDocument();
    expect(requestsOf(warnMock)[0]).toEqual({
      url: '/api/background_tasks/admin/workers',
      method: 'GET',
    });
    cleanup();

    let signal: AbortSignal | undefined;
    const abortMock = vi.fn(async (req: Request) => {
      signal = req.signal;
      return new Promise<Response>(() => {});
    });
    vi.stubGlobal('fetch', abortMock);
    const { unmount } = render(<WorkerHealthBanner backlog={3} />);
    await waitFor(() => expect(abortMock).toHaveBeenCalled());
    expect(signal?.aborted).toBe(false);
    unmount();
    expect(signal?.aborted).toBe(true);

    const failMock = stubFetch(403, { detail: 'nope' });
    const { container } = render(<WorkerHealthBanner backlog={3} />);
    await waitFor(() => expect(failMock).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
