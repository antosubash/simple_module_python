import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const state = vi.hoisted(() => ({
  autoFinishReload: true,
  maps: [] as Map<string, File>[],
  reload: vi.fn(),
  runResumable: vi.fn(),
  findSession: vi.fn(),
  discardSession: vi.fn(),
}));

vi.mock('react', async (importOriginal) => {
  const react = await importOriginal<typeof import('react')>();
  return {
    ...react,
    useRef: <T>(initial: T) => {
      const ref = react.useRef(initial);
      if (initial instanceof Map && !state.maps.includes(ref.current as Map<string, File>)) {
        state.maps.push(ref.current as Map<string, File>);
      }
      return ref;
    },
  };
});
vi.mock('@inertiajs/react', () => ({
  router: {
    reload: (options?: { onFinish?: () => void }) => {
      state.reload(options);
      if (state.autoFinishReload) options?.onFinish?.();
    },
  },
}));
vi.mock('../file_storage/ui/utils/constants', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../file_storage/ui/utils/constants')>()),
  UPLOAD_CONCURRENCY: 1,
}));
vi.mock('../file_storage/ui/utils/resumable-upload', () => ({
  runResumable: (...args: unknown[]) => state.runResumable(...args),
  findSession: (...args: unknown[]) => state.findSession(...args),
  discardSession: (...args: unknown[]) => state.discardSession(...args),
}));

import type { RemoteSession } from '../file_storage/ui/utils/resumable-upload';
import { saveSessionId } from '../file_storage/ui/utils/resume-store';
import { UploadAbortedError, UploadFailedError } from '../file_storage/ui/utils/upload-errors';
import { parseFailureReason, useUploadQueue } from '../file_storage/ui/utils/upload-queue';

class FakeXhr {
  static instances: FakeXhr[] = [];
  status = 0;
  responseText = '';
  aborted = false;
  private handlers: Record<string, (() => void) | undefined> = {};
  private progress?: (event: { lengthComputable: boolean; loaded: number; total: number }) => void;
  upload = {
    addEventListener: (_t: string, fn: (e: never) => void) => {
      this.progress = fn as never;
    },
  };
  constructor() {
    FakeXhr.instances.push(this);
  }
  open() {}
  send() {}
  addEventListener(type: string, fn: () => void) {
    this.handlers[type] = fn;
  }
  abort() {
    this.aborted = true;
    this.handlers.abort?.();
  }
  emitProgress(loaded: number, total: number) {
    this.progress?.({ lengthComputable: true, loaded, total });
  }
  respond(status: number, body = '') {
    this.status = status;
    this.responseText = body;
    this.handlers.load?.();
  }
  fail() {
    this.handlers.error?.();
  }
}

const deferred = <T>() => {
  let resolve!: (v: T) => void;
  return {
    promise: new Promise<T>((done) => {
      resolve = done;
    }),
    resolve,
  };
};
const file = (name = 'huge.zip', size?: number) =>
  new File([size === undefined ? 'payload' : new Uint8Array(size)], name, {
    type: 'application/zip',
    lastModified: 1,
  });
const TOO_LARGE = JSON.stringify({
  detail: { code: 'file_storage.too_large', message: 'exceeds the 25 MB limit' },
});

beforeEach(() => {
  state.autoFinishReload = true;
  state.maps.length = 0;
  state.reload.mockReset();
  state.runResumable.mockReset().mockResolvedValue(undefined);
  state.findSession.mockReset().mockResolvedValue(null);
  state.discardSession.mockReset().mockResolvedValue(undefined);
  FakeXhr.instances = [];
  window.localStorage.clear();
  vi.stubGlobal('XMLHttpRequest', FakeXhr);
});
afterEach(() => {
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe('parseFailureReason & XHR queue', () => {
  test('parseFailureReason extracts API messages and ignores HTML/empty/unstructured bodies', () => {
    expect(parseFailureReason(TOO_LARGE)).toBe('exceeds the 25 MB limit');
    expect(parseFailureReason(JSON.stringify({ detail: 'Not authenticated' }))).toBe(
      'Not authenticated',
    );
    for (const body of ['<html>502</html>', '', '{"ok":false}'])
      expect(parseFailureReason(body)).toBeUndefined();
  });

  test('tracks progress, handles 413/network failure, retries, and blocks dismissed retry', async () => {
    const { result } = renderHook(() => useUploadQueue());
    let b1!: ReturnType<typeof result.current.start>;
    act(() => {
      b1 = result.current.start([file('logo.png')]);
    });
    act(() => FakeXhr.instances[0].emitProgress(32, 128));
    expect(result.current.jobs[0]).toMatchObject({ percent: 25, status: 'uploading' });
    await act(async () => {
      FakeXhr.instances[0].respond(201, '{}');
      expect(await b1).toEqual({ uploaded: 1, failed: [] });
    });
    expect(result.current.jobs).toEqual([]);

    let b2!: ReturnType<typeof result.current.start>;
    act(() => {
      b2 = result.current.start([file()]);
    });
    await act(async () => {
      FakeXhr.instances[1].respond(413, TOO_LARGE);
      expect(await b2).toEqual({ uploaded: 0, failed: ['huge.zip'] });
    });
    expect(result.current.jobs[0]).toMatchObject({
      status: 'error',
      reason: 'exceeds the 25 MB limit',
    });

    let retried!: Promise<boolean>;
    act(() => {
      retried = result.current.retry(result.current.jobs[0].id);
    });
    await act(async () => {
      FakeXhr.instances[2].fail();
      expect(await retried).toBe(false);
    });
    const id = result.current.jobs[0].id;
    act(() => result.current.dismiss(id));
    await expect(result.current.retry(id)).resolves.toBe(false);
  });

  test('cancels active or queued XHR uploads without starting cancelled queued transport', async () => {
    const { result } = renderHook(() => useUploadQueue());
    let batch!: ReturnType<typeof result.current.start>;
    act(() => {
      batch = result.current.start([file('first.txt'), file('second.txt')]);
    });
    expect(FakeXhr.instances).toHaveLength(1);
    act(() => result.current.cancel(result.current.jobs[1].id));

    await act(async () => {
      FakeXhr.instances[0].respond(201, '{}');
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(FakeXhr.instances).toHaveLength(1);
    await act(async () => expect(await batch).toEqual({ uploaded: 1, failed: [] }));

    let b2!: ReturnType<typeof result.current.start>;
    act(() => {
      b2 = result.current.start([file('cancel.zip')]);
    });
    await act(async () => {
      result.current.cancel(result.current.jobs[0].id);
      expect(await b2).toEqual({ uploaded: 0, failed: [] });
    });
    expect(FakeXhr.instances[1].aborted).toBe(true);
  });
});

describe('resumable queue routing & lifecycle', () => {
  const THRESHOLD = 100;
  const partial: RemoteSession = {
    id: 'sess',
    total_size: 200,
    part_size: 50,
    total_parts: 4,
    status: 'active',
    parts: [{ no: 1, etag: 'e', size: 50 }],
  };

  test('routes <= threshold to XHR and > threshold to runResumable', async () => {
    const { result } = renderHook(() => useUploadQueue({ directThresholdBytes: THRESHOLD }));
    act(() => {
      void result.current.start([file('small.bin', THRESHOLD)]);
    });
    await waitFor(() => expect(FakeXhr.instances).toHaveLength(1));
    expect(state.runResumable).not.toHaveBeenCalled();

    state.runResumable.mockImplementation(async (_f, opts) => opts.onProgress(50, 200));
    let batch!: ReturnType<typeof result.current.start>;
    act(() => {
      batch = result.current.start([file('movie.bin', 200)]);
    });
    await act(async () => expect(await batch).toEqual({ uploaded: 1, failed: [] }));
  });

  test('handles resumable failure, retry without prompt, resume, startOver, and 0-part auto-resume', async () => {
    state.runResumable.mockRejectedValueOnce(new UploadFailedError(413, 'over the quota'));
    const { result } = renderHook(() => useUploadQueue({ directThresholdBytes: THRESHOLD }));
    let batch!: ReturnType<typeof result.current.start>;
    act(() => {
      batch = result.current.start([file('movie.bin', 200)]);
    });
    await act(async () => expect((await batch).failed).toEqual(['movie.bin']));
    expect(result.current.jobs[0]).toMatchObject({ status: 'error', reason: 'over the quota' });

    state.findSession.mockResolvedValueOnce({ id: 's', parts: [{ no: 1, etag: 'e', size: 10 }] });
    await act(async () => expect(await result.current.retry(result.current.jobs[0].id)).toBe(true));

    state.findSession.mockResolvedValueOnce(partial);
    await act(async () => {
      await result.current.start([file('movie.bin', 200)]);
    });
    expect(result.current.jobs[0]).toMatchObject({ status: 'resumable', percent: 25 });
    await act(async () =>
      expect(await result.current.resume(result.current.jobs[0].id)).toBe(true),
    );

    state.findSession.mockResolvedValueOnce(partial);
    await act(async () => {
      await result.current.start([file('movie.bin', 200)]);
    });
    await act(async () => {
      await result.current.startOver(result.current.jobs[0].id);
    });
    expect(state.discardSession).toHaveBeenCalledWith(expect.any(File), 'sess');

    state.findSession.mockResolvedValueOnce({ id: 'empty', parts: [] });
    await act(async () => {
      await result.current.start([file('movie.bin', 200)]);
    });
    expect(state.runResumable).toHaveBeenLastCalledWith(
      expect.any(File),
      expect.anything(),
      expect.objectContaining({ id: 'empty' }),
    );
  });

  test('cancelling active upload discards session; cancel during lookup starts no transport; cleanup keeps failed files', async () => {
    let signal!: AbortSignal;
    state.runResumable.mockImplementation(
      (_f: File, opts: { signal: AbortSignal }) =>
        new Promise((_res, rej) => {
          signal = opts.signal;
          signal.addEventListener('abort', () => rej(new UploadAbortedError()));
        }),
    );
    const activeFile = file('movie.bin', 200);
    saveSessionId(activeFile, 'sess');
    const { result } = renderHook(() => useUploadQueue({ directThresholdBytes: THRESHOLD }));
    let b1!: ReturnType<typeof result.current.start>;
    act(() => {
      b1 = result.current.start([activeFile]);
    });
    await waitFor(() => expect(state.runResumable).toHaveBeenCalled());
    await act(async () => {
      result.current.cancel(result.current.jobs[0].id);
      expect(await b1).toEqual({ uploaded: 0, failed: [] });
    });
    expect(signal.aborted).toBe(true);
    expect(state.discardSession).toHaveBeenCalledWith(expect.any(File), 'sess');

    state.runResumable.mockReset().mockResolvedValue(undefined);
    state.autoFinishReload = false;
    const lookup = deferred<RemoteSession | null>();
    state.findSession.mockReturnValue(lookup.promise);
    let b2!: ReturnType<typeof result.current.start>;
    act(() => {
      b2 = result.current.start([file('ex.txt', 200)]);
    });
    act(() => result.current.cancel(result.current.jobs[0].id));
    await act(async () => {
      lookup.resolve(partial);
      expect(await b2).toEqual({ uploaded: 0, failed: [] });
    });
    expect(state.runResumable).not.toHaveBeenCalled();
    expect(state.maps.every((m) => m.size === 0)).toBe(true);

    state.reload.mockClear();
    state.findSession.mockResolvedValue(null);
    state.runResumable.mockRejectedValueOnce(new Error('lost'));
    await act(async () => {
      await result.current.start([file('a.txt', 200), file('b.txt', 200)]);
    });
    act(() => state.reload.mock.calls[0][0].onFinish());
    expect(result.current.jobs.map((j) => j.status)).toEqual(['error']);
    expect(state.maps[0].size).toBe(1);
    await act(async () => {
      state.runResumable.mockResolvedValue(undefined);
      expect(await result.current.retry(result.current.jobs[0].id)).toBe(true);
    });
    act(() => state.reload.mock.calls[1][0].onFinish());
    expect(state.maps[0].size).toBe(0);
  });

  test('cancelling during retry lookup or startOver disposal starts no upload transport', async () => {
    state.runResumable.mockRejectedValueOnce(new Error('connection lost'));
    const { result } = renderHook(() => useUploadQueue({ directThresholdBytes: THRESHOLD }));
    await act(async () => {
      await result.current.start([file('retry.bin', 200)]);
    });
    expect(result.current.jobs[0].status).toBe('error');
    state.runResumable.mockReset().mockResolvedValue(undefined);
    const retryLookup = deferred<RemoteSession | null>();
    state.findSession.mockClear().mockReturnValueOnce(retryLookup.promise);
    let retried!: Promise<boolean>;
    act(() => {
      retried = result.current.retry(result.current.jobs[0].id);
    });
    expect(state.findSession).toHaveBeenCalledTimes(1);
    act(() => result.current.cancel(result.current.jobs[0].id));
    await act(async () => {
      retryLookup.resolve(null);
      expect(await retried).toBe(false);
    });
    expect(state.runResumable).not.toHaveBeenCalled();
    expect(result.current.jobs).toEqual([]);

    state.runResumable.mockRejectedValueOnce(new Error('connection lost'));
    state.findSession.mockResolvedValueOnce(partial);
    await act(async () => {
      await result.current.start([file('reset.bin', 200)]);
    });
    expect(result.current.jobs[0].status).toBe('resumable');
    state.runResumable.mockReset().mockResolvedValue(undefined);
    const discard = deferred<void>();
    state.discardSession.mockClear().mockReturnValueOnce(discard.promise);
    let restarted!: Promise<boolean>;
    act(() => {
      restarted = result.current.startOver(result.current.jobs[0].id);
    });
    expect(state.discardSession).toHaveBeenCalledTimes(1);
    act(() => result.current.cancel(result.current.jobs[0].id));
    await act(async () => {
      discard.resolve();
      expect(await restarted).toBe(false);
    });
    expect(state.runResumable).not.toHaveBeenCalled();
    expect(result.current.jobs).toEqual([]);
  });
});
