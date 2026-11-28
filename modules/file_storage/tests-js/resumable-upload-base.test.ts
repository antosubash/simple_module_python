import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import {
  discardSession,
  findSession,
  runResumable,
} from '../file_storage/ui/utils/resumable-upload';
import { resumeKey } from '../file_storage/ui/utils/resume-store';
import { UploadAbortedError } from '../file_storage/ui/utils/upload-errors';

const PART = 10;

class BaseRecordingServer {
  calls: string[] = [];
  total = 0;

  fetch = async (request: Request): Promise<Response> => {
    const method = request.method;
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
      return json(200, { ok: true });
    }
    if (method === 'POST') {
      const body = JSON.parse(bodyText);
      this.total = body.total_size;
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
      parts: [],
    };
  }
}

class FakeXhr {
  status = 0;
  responseText = '';
  private handlers: Record<string, () => void> = {};
  private url = '';
  upload = { addEventListener: (_t: string, _fn: unknown) => {} };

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
    this.handlers.abort?.();
  }
  send(_blob: Blob) {
    setTimeout(() => {
      this.status = 200;
      this.handlers.load?.();
    }, 1);
  }
}

let server: BaseRecordingServer;

function sampleFile(name = 'report.bin') {
  return new File([new Uint8Array(PART * 2 - 2)], name, { lastModified: 4321 });
}

beforeEach(() => {
  server = new BaseRecordingServer();
  vi.stubGlobal('fetch', server.fetch);
  vi.stubGlobal('XMLHttpRequest', FakeXhr);
  window.localStorage.clear();
});

afterEach(() => vi.unstubAllGlobals());

describe('resumable upload base URL', () => {
  test('uses the default base URL when base is omitted', async () => {
    const file = sampleFile();
    await runResumable(file, {
      signal: new AbortController().signal,
      onProgress: vi.fn(),
      backoffMs: 0,
    });

    expect(server.calls).toEqual([
      'POST /api/file-storage/uploads',
      'POST /api/file-storage/uploads/sess-1/part-urls',
      'POST /api/file-storage/uploads/sess-1/part-urls',
      'POST /api/file-storage/uploads/sess-1/complete',
    ]);
  });

  test('routes create, part-urls, and complete through a custom base URL', async () => {
    const file = sampleFile();
    await runResumable(file, {
      signal: new AbortController().signal,
      onProgress: vi.fn(),
      backoffMs: 0,
      base: '/api/files/uploads',
    });

    expect(server.calls).toEqual([
      'POST /api/files/uploads',
      'POST /api/files/uploads/sess-1/part-urls',
      'POST /api/files/uploads/sess-1/part-urls',
      'POST /api/files/uploads/sess-1/complete',
    ]);
  });

  test('strips trailing slashes from custom base URLs', async () => {
    const file = sampleFile();
    await runResumable(file, {
      signal: new AbortController().signal,
      onProgress: vi.fn(),
      backoffMs: 0,
      base: '/api/files/uploads///',
    });

    expect(server.calls).toEqual([
      'POST /api/files/uploads',
      'POST /api/files/uploads/sess-1/part-urls',
      'POST /api/files/uploads/sess-1/part-urls',
      'POST /api/files/uploads/sess-1/complete',
    ]);
  });

  test('discards a session created during abort using the custom base URL', async () => {
    const controller = new AbortController();
    const running = runResumable(sampleFile(), {
      signal: controller.signal,
      onProgress: vi.fn(),
      backoffMs: 0,
      base: '/api/files/uploads/',
    });
    controller.abort();

    await expect(running).rejects.toBeInstanceOf(UploadAbortedError);
    expect(server.calls).toEqual(['POST /api/files/uploads', 'DELETE /api/files/uploads/sess-1']);
  });

  test('findSession and discardSession honor a custom base URL and trailing slash', async () => {
    const file = sampleFile();
    server.total = file.size;
    window.localStorage.setItem(resumeKey(file, '/api/files/uploads'), 'sess-1');

    const found = await findSession(file, '/api/files/uploads/');
    expect(found).toMatchObject({ id: 'sess-1', status: 'active' });

    await discardSession(file, 'sess-1', '/api/files/uploads/');
    expect(server.calls).toEqual([
      'GET /api/files/uploads/sess-1',
      'DELETE /api/files/uploads/sess-1',
    ]);
    expect(window.localStorage.getItem(resumeKey(file, '/api/files/uploads'))).toBeNull();
  });

  test('isolates resume storage per endpoint while preserving legacy default key', async () => {
    const file = sampleFile();
    server.total = file.size;
    window.localStorage.setItem(resumeKey(file), 'default-sess');
    window.localStorage.setItem(resumeKey(file, '/api/files/uploads'), 'custom-sess');

    // A 404 at the custom endpoint clears only the custom endpoint's key.
    vi.stubGlobal('fetch', async () => new Response('{}', { status: 404 }));
    expect(await findSession(file, '/api/files/uploads/')).toBeNull();
    expect(window.localStorage.getItem(resumeKey(file, '/api/files/uploads'))).toBeNull();
    expect(window.localStorage.getItem(resumeKey(file))).toBe('default-sess');

    // Discarding at the custom endpoint does not touch the default endpoint's record.
    await discardSession(file, 'custom-sess', '/api/files/uploads');
    expect(window.localStorage.getItem(resumeKey(file))).toBe('default-sess');
  });

  test('falls back to the default base URL when base is blank', async () => {
    const file = sampleFile();
    server.total = file.size;
    window.localStorage.setItem(resumeKey(file), 'sess-1');

    await findSession(file, '   ');
    expect(server.calls).toEqual(['GET /api/file-storage/uploads/sess-1']);
  });
});
