import { afterEach, describe, expect, it, vi } from 'vitest';

vi.hoisted(() => {
  if (!globalThis.location) {
    (globalThis as { location?: { origin: string } }).location = { origin: 'http://localhost' };
  }
});
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import {
  EM_DASH,
  formatCompactPayload,
  formatDuration,
  formatPayload,
  formatSoftware,
  formatTs,
  formatUptime,
  shortenId,
} from '../background_tasks/ui/utils/constants';
import {
  discardOutboxMessage,
  retryOutboxMessage,
  shortName,
} from '../background_tasks/ui/utils/outbox';
import { retryExecution } from '../background_tasks/ui/utils/retry';
import { requestsOf, stubFetch } from './stub-fetch';

describe('outbox & retry actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('retries and discards outbox messages via the expected endpoints', async () => {
    const retryMock = stubFetch(200, { id: 'm1', status: 'pending' });
    expect(await retryOutboxMessage('m1')).toBe(true);
    expect(requestsOf(retryMock)).toContainEqual({
      url: '/api/background_tasks/admin/outbox/m1/retry',
      method: 'POST',
    });

    const discardMock = stubFetch(204);
    expect(await discardOutboxMessage('m1')).toBe(true);
    expect(requestsOf(discardMock)).toContainEqual({
      url: '/api/background_tasks/admin/outbox/m1',
      method: 'DELETE',
    });
  });

  it('shows a translated conflict message rather than server English', async () => {
    stubFetch(409, { detail: 'Only dead messages can be retried' });
    expect(await retryOutboxMessage('m1')).toBe(false);
    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).not.toHaveBeenCalledWith('Only dead messages can be retried');
  });

  it('shortName strips dotted event prefixes', () => {
    expect(shortName('orders.contracts.events.OrderPlaced')).toBe('OrderPlaced');
    expect(shortName('Plain')).toBe('Plain');
  });

  it('deduplicates concurrent retryExecution clicks until the request settles', async () => {
    const row = { id: 'abc', task_name: 'demo.task' };
    const fetchMock = stubFetch(200, { id: 'new' });
    const results = await Promise.all([1, 2, 3, 4, 5].map(() => retryExecution(row)));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(results.every((r) => r?.id === 'new')).toBe(true);

    await retryExecution(row);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe('task formatters', () => {
  it('formatDuration handles unfinished, negative, sub-second, second, and minute spans', () => {
    expect(formatDuration('2026-09-03T09:41:05Z', null)).toBe(EM_DASH);
    expect(formatDuration(null, '2026-09-03T09:41:17Z')).toBe(EM_DASH);
    expect(formatDuration('2026-09-03T09:41:17Z', '2026-09-03T09:41:05Z')).toBe(EM_DASH);
    expect(formatDuration('2026-09-03T09:41:05.000Z', '2026-09-03T09:41:05.420Z')).toBe('420ms');
    expect(formatDuration('2026-09-03T09:41:05Z', '2026-09-03T09:41:17.400Z')).toBe('12.4s');
    expect(formatDuration('2026-09-03T09:41:05Z', '2026-09-03T09:43:35Z')).toBe('2m 30s');
  });

  it('formatUptime formats days/hours/minutes/seconds and rejects invalid values', () => {
    expect(formatUptime(4 * 86_400 + 2 * 3600)).toBe('4d 2h');
    expect(formatUptime(5 * 3600 + 12 * 60)).toBe('5h 12m');
    expect(formatUptime(7 * 60 + 30)).toBe('7m');
    expect(formatUptime(42)).toBe('42s');
    expect(formatUptime(null)).toBeNull();
    expect(formatUptime(Number.NaN)).toBeNull();
    expect(formatUptime(-1)).toBeNull();
  });

  it('formatSoftware normalises celery wire names', () => {
    expect(formatSoftware('py-celery:5.4.0')).toBe('celery 5.4.0');
    expect(formatSoftware('py-celery')).toBe('celery');
    expect(formatSoftware('node-celery:1.2.3')).toBe('node-celery 1.2.3');
    expect(formatSoftware(null)).toBeNull();
  });

  it('formatPayload and formatCompactPayload handle lists, mappings, empties, and cycles', () => {
    expect(formatPayload(['a91f2c'])).toBe('[ "a91f2c" ]');
    expect(formatPayload({ size: 512 })).toBe('{ "size": 512 }');
    expect(formatPayload([])).toBe('[]');
    expect(formatPayload({})).toBe('{}');
    const cyclic: Record<string, unknown> = {};
    cyclic.self = cyclic;
    expect(formatPayload(cyclic)).toBe('<unserialisable>');

    expect(formatCompactPayload({ size: 512, mode: 'fit' })).toBe('{"size": 512, "mode": "fit"}');
    expect(formatCompactPayload(['a91f2c', 'b02d'])).toBe('["a91f2c", "b02d"]');
    expect(formatCompactPayload([])).toBe('[]');
  });

  it('shortenId and formatTs format identifiers and timestamps consistently', () => {
    expect(shortenId('c1a47f2e-0b3d-4e5a-9c8b-1f0d7e558de2')).toBe('c1a4…8de2');
    expect(shortenId('abc123')).toBe('abc123');
    const stamp = new Date(2026, 8, 3, 8, 48, 40).toISOString();
    expect(formatTs(stamp)).toBe('3 Sep 08:48:40');
    expect(formatTs(null)).toBe(EM_DASH);
    expect(formatTs('not a time')).toBe(EM_DASH);
  });
});
