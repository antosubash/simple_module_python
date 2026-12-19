import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import {
  discardSession,
  findSession,
  PART_CONCURRENCY,
  runResumable,
} from '../file_storage/ui/utils/resumable-upload';
import { resumeKey } from '../file_storage/ui/utils/resume-store';
import { UploadAbortedError, UploadFailedError } from '../file_storage/ui/utils/upload-errors';

const PART = 10;

class FakeServer {
  calls: string[] = [];
  puts: { url: string; size: number }[] = [];
  held = new Map<number, string>();
  putStatuses = new Map<number, number[]>();
  inFlight = 0;
  maxInFlight = 0;
  completeBody: unknown = null;
  completeStatus = 200;
  total = 0;

  fetch = async (request: Request): Promise<Response> => {
    const { method } = request;
    const url = new URL(request.url).pathname;
    const bodyText = await request.text();
    this.calls.push(`${method} ${url}`);
    const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

    if (method === 'POST' && url.endsWith('/part-urls')) {
      const { parts } = JSON.parse(bodyText);
      return json(200, {
        direct: true,
        urls: Object.fromEntries(
          parts.map((n: number) => [String(n), `https://s3.test/part/${n}`]),
        ),
      });
    }
    if (method === 'POST' && url.endsWith('/complete')) {
      this.completeBody = JSON.parse(bodyText);
      return json(this.completeStatus, { detail: { code: 'x', message: 'parts do not match' } });
    }
    if (method === 'POST') {
      this.total = JSON.parse(bodyText).total_size;
      return json(201, this.session());
    }
    if (method === 'GET') return json(200, this.session());
    if (method === 'DELETE') return new Response(null, { status: 204 });
    throw new Error(`unexpected ${method} ${url}`);
  };

  session() {
    return {
      id: 'sess-1',
      total_size: this.total,
      part_size: PART,
      total_parts: Math.ceil(this.total / PART),
      status: 'active',
      parts: [...this.held].map(([no, etag]) => ({ no, etag, size: PART })),
    };
  }
}

let server: FakeServer;

class FakeXhr {
  status = 0;
  responseText = '';
  private handlers: Record<string, () => void> = {};
  private url = '';
  private aborted = false;
  upload = { addEventListener: () => {} };

  open(_method: string, url: string) {
    this.url = url;
  }
  addEventListener(type: string, fn: () => void) {
    this.handlers[type] = fn;
  }
  getResponseHeader(name: string) {
    return name === 'ETag' ? `"etag-${this.url.split('/').pop()}"` : null;
  }
  abort() {
    this.aborted = true;
    this.handlers.abort?.();
  }
  send(blob: Blob) {
    const n = Number(this.url.split('/').pop());
    server.puts.push({ url: this.url, size: blob.size });
    server.inFlight += 1;
    server.maxInFlight = Math.max(server.maxInFlight, server.inFlight);
    setTimeout(() => {
      server.inFlight -= 1;
      if (this.aborted) return;
      this.status = server.putStatuses.get(n)?.shift() ?? 200;
      this.handlers.load?.();
    }, 1);
  }
}

const bigFile = (parts: number, name = 'movie.bin') =>
  new File([new Uint8Array(PART * parts - 3)], name, { lastModified: 1234 });
const opts = (signal = new AbortController().signal, base?: string) => ({
  signal,
  onProgress: vi.fn(),
  backoffMs: 0,
  ...(base === undefined ? {} : { base }),
});

beforeEach(() => {
  server = new FakeServer();
  vi.stubGlobal('fetch', server.fetch);
  vi.stubGlobal('XMLHttpRequest', FakeXhr);
  window.localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

describe('runResumable', () => {
  test('chunks parts up to PART_CONCURRENCY, persists key mid-run, and completes with etags', async () => {
    const file = bigFile(9);
    const key = resumeKey(file);
    let seenDuringComplete: string | null = null;
    const orig = server.fetch;
    vi.stubGlobal('fetch', async (req: Request) => {
      if (req.url.endsWith('/complete')) seenDuringComplete = window.localStorage.getItem(key);
      return orig(req);
    });

    const o = opts();
    await runResumable(file, o);
    expect(server.puts).toHaveLength(9);
    expect(server.maxInFlight).toBeLessThanOrEqual(PART_CONCURRENCY);
    expect(server.maxInFlight).toBeGreaterThan(1);
    expect(server.puts.find((p) => p.url.endsWith('/9'))?.size).toBe(PART - 3);
    expect((server.completeBody as { parts: unknown[] }).parts).toHaveLength(9);
    expect(o.onProgress).toHaveBeenLastCalledWith(file.size, file.size);
    expect(seenDuringComplete).toBe('sess-1');
    expect(window.localStorage.getItem(key)).toBeNull();
  });

  test('skips held parts on resume and retries transient failures up to 4 attempts', async () => {
    const file = bigFile(4);
    server.total = file.size;
    server.held = new Map([
      [1, '"e1"'],
      [3, '"e3"'],
    ]);
    server.putStatuses.set(2, [500, 403]);
    await runResumable(file, opts(), server.session() as never);
    expect(server.puts.filter((p) => p.url.endsWith('/1'))).toHaveLength(0);
    expect(server.puts.filter((p) => p.url.endsWith('/3'))).toHaveLength(0);
    expect(server.puts.filter((p) => p.url.endsWith('/2'))).toHaveLength(3);
    expect(server.puts.filter((p) => p.url.endsWith('/4'))).toHaveLength(1);
    expect(
      server.calls.filter((c) => c === 'POST /api/file-storage/uploads/sess-1/part-urls'),
    ).toHaveLength(4);
    expect(
      (server.completeBody as { parts: { n: number }[] }).parts.map((p) => p.n).sort(),
    ).toEqual([1, 2, 3, 4]);
    expect(server.calls.some((c) => c === 'POST /api/file-storage/uploads')).toBe(false);

    server.puts = [];
    server.held.clear();
    server.putStatuses.set(1, [500, 500, 500, 500]);
    const failing = bigFile(1);
    await expect(runResumable(failing, opts())).rejects.toBeInstanceOf(UploadFailedError);
    expect(server.puts).toHaveLength(4);
    expect(window.localStorage.getItem(resumeKey(failing))).toBe('sess-1');
  });

  test('rejects 400 without retry, surfaces complete errors, and aborts cleanly', async () => {
    server.putStatuses.set(1, [400]);
    await expect(runResumable(bigFile(1), opts())).rejects.toMatchObject({ status: 400 });
    expect(server.puts).toHaveLength(1);

    server.completeStatus = 409;
    await expect(runResumable(bigFile(1), opts())).rejects.toMatchObject({
      status: 409,
      reason: 'parts do not match',
    });

    const c = new AbortController();
    const running = runResumable(bigFile(3), opts(c.signal, '/api/files/uploads///'));
    c.abort();
    await expect(running).rejects.toBeInstanceOf(UploadAbortedError);
    expect(server.calls).toContain('DELETE /api/files/uploads/sess-1');
  });
});

describe('base URL routing & session lookup', () => {
  test('routes custom bases, falls back on blank, and isolates storage across 404/offline/blocked storage', async () => {
    const file = bigFile(2);
    await runResumable(file, opts(undefined, '/api/files/uploads///'));
    expect(server.calls).toEqual([
      'POST /api/files/uploads',
      'POST /api/files/uploads/sess-1/part-urls',
      'POST /api/files/uploads/sess-1/part-urls',
      'POST /api/files/uploads/sess-1/complete',
    ]);

    server.calls = [];
    server.total = file.size;
    window.localStorage.setItem(resumeKey(file), 'default-sess');
    window.localStorage.setItem(resumeKey(file, '/api/files/uploads'), 'custom-sess');
    expect(await findSession(file, '/api/files/uploads/')).toMatchObject({ id: 'sess-1' });
    await findSession(file, '   ');
    expect(server.calls).toContain('GET /api/file-storage/uploads/default-sess');

    vi.stubGlobal('fetch', async () => new Response('{}', { status: 404 }));
    expect(await findSession(file, '/api/files/uploads/')).toBeNull();
    expect(window.localStorage.getItem(resumeKey(file, '/api/files/uploads'))).toBeNull();
    expect(window.localStorage.getItem(resumeKey(file))).toBe('default-sess');

    vi.stubGlobal('fetch', async () => {
      throw new TypeError('offline');
    });
    expect(await findSession(file)).toBeNull();
    expect(window.localStorage.getItem(resumeKey(file))).toBe('default-sess');

    const spy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(await findSession(file)).toBeNull();
    spy.mockRestore();

    vi.stubGlobal('fetch', server.fetch);
    await discardSession(file, 'sess-1', '/api/files/uploads/');
    expect(server.calls).toContain('DELETE /api/files/uploads/sess-1');
    expect(window.localStorage.getItem(resumeKey(file))).toBe('default-sess');
  });
});
