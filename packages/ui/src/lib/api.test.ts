import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const handlers = vi.hoisted(
  () => ({}) as Record<string, (e: { detail: { page: unknown } }) => void>,
);
vi.mock('@inertiajs/react', () => ({
  router: {
    on: (name: string, cb: (e: { detail: { page: unknown } }) => void) => {
      handlers[name] = cb;
      return () => {};
    },
  },
}));

import { apiFetch, apiResult, createApi, currentCsrfToken, setCsrfToken } from './api';

interface paths {
  '/api/things/{id}': {
    get: {
      parameters: { path: { id: string } };
      responses: { 200: { content: { 'application/json': { id: string } } } };
    };
    post: {
      parameters: { path: { id: string } };
      requestBody: { content: { 'application/json': { name: string } } };
      responses: {
        201: { content: { 'application/json': { id: string; name: string } } };
        422: { content: { 'application/json': unknown } };
      };
    };
  };
}

function stubFetch(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fetchMock = vi.fn(
    async (_input: Request) =>
      new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json', ...headers },
      }),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const sent = (mock: ReturnType<typeof stubFetch>) => mock.mock.calls[0][0];
const postThing = (api = createApi<paths>(), headers?: Record<string, string>) =>
  api.POST('/api/things/{id}', { params: { path: { id: '1' } }, body: { name: 'a' }, headers });

beforeEach(() => setCsrfToken('tok-1'));
afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(undefined);
  document.body.innerHTML = '';
});

describe('createApi CSRF and options', () => {
  it('sends CSRF token on POST, omits on GET, and tracks initial DOM + Inertia token rotation', async () => {
    const postMock = stubFetch(201, { id: '1', name: 'a' });
    const api = createApi<paths>();
    const res = await apiResult(postThing(api));
    expect(res).toMatchObject({ ok: true, status: 201, data: { id: '1', name: 'a' } });
    expect(sent(postMock).headers.get('X-CSRF-Token')).toBe('tok-1');
    expect(sent(postMock).credentials).toBe('same-origin');

    const getMock = stubFetch(200, { id: '1' });
    await api.GET('/api/things/{id}', { params: { path: { id: '1' } } });
    expect(sent(getMock).headers.has('X-CSRF-Token')).toBe(false);

    setCsrfToken(undefined);
    document.body.innerHTML =
      '<script data-page="app" type="application/json">{"props":{"csrfToken":"initial"}}</script>';
    expect(currentCsrfToken()).toBe('initial');

    for (const [event, props, expected] of [
      ['navigate', { csrfToken: 'login' }, 'login'],
      ['success', { items: [1], csrfToken: 'rotated' }, 'rotated'],
      ['navigate', {}, null],
    ] as const) {
      handlers[event]({ detail: { page: { props } } });
      const m = stubFetch(201, {});
      await postThing(api);
      expect(sent(m).headers.get('X-CSRF-Token')).toBe(expected);
    }
  });

  it('prefers per-client token, keeps explicit header, and omits token when anonymous or cross-origin', async () => {
    const first = stubFetch(201, {});
    await postThing(createApi<paths>({ csrfToken: () => 'page-prop' }));
    expect(sent(first).headers.get('X-CSRF-Token')).toBe('page-prop');

    const second = stubFetch(201, {});
    await postThing(createApi<paths>(), { 'X-CSRF-Token': 'explicit' });
    expect(sent(second).headers.get('X-CSRF-Token')).toBe('explicit');

    setCsrfToken(null);
    const anon = stubFetch(201, {});
    await postThing();
    expect(sent(anon).headers.has('X-CSRF-Token')).toBe(false);

    setCsrfToken('tok-1');
    for (const [url, expected] of [
      ['https://evil.example/steal', null],
      ['//evil.example/steal', null],
      [`${window.location.origin}/api/x`, 'tok-1'],
    ] as const) {
      const m = stubFetch(200, {});
      await apiFetch(url, { method: 'POST', json: {} });
      expect(sent(m).headers.get('X-CSRF-Token')).toBe(expected);
    }
    const foreign = stubFetch(201, {});
    await postThing(createApi<paths>({ baseUrl: 'https://evil.example' }));
    expect(sent(foreign).headers.has('X-CSRF-Token')).toBe(false);
  });
});

describe('apiResult and apiFetch envelopes', () => {
  it('normalises 409 detail, 422 fieldErrors, FormData + AbortSignal, and response headers', async () => {
    stubFetch(409, { detail: 'slug_taken' });
    expect(await apiResult(postThing())).toMatchObject({
      ok: false,
      status: 409,
      detail: 'slug_taken',
      data: null,
    });

    stubFetch(422, {
      detail: [
        { loc: ['body', 'name'], msg: 'too short' },
        { loc: ['body', 'items', 0], msg: 'bad item' },
      ],
    });
    expect((await apiResult(postThing())).fieldErrors).toEqual({
      name: 'too short',
      '0': 'bad item',
    });

    const formMock = stubFetch(204, undefined, { 'X-Request-Id': 'empty-body' });
    const body = new FormData();
    body.append('file', new Blob(['file-bytes']), 'logo.png');
    body.append('note', 'note-text');
    const controller = new AbortController();
    const upload = await apiFetch('/api/upload', {
      method: 'POST',
      body,
      signal: controller.signal,
    });
    expect(upload).toMatchObject({ ok: true, status: 204, data: null });
    expect(upload.headers.get('X-Request-Id')).toBe('empty-body');
    const req = sent(formMock);
    expect(req.headers.get('X-CSRF-Token')).toBe('tok-1');
    expect(req.headers.get('Content-Type')).toMatch(/^multipart\/form-data; boundary=/);
    const multipartText = await req.clone().text();
    expect(multipartText).toContain('name="file"');
    expect(multipartText).toContain('name="note"');
    expect(multipartText).toContain('note-text');
    expect(body.get('file')).toBeInstanceOf(Blob);
    expect(await (body.get('file') as Blob).text()).toBe('file-bytes');
    expect((body.get('file') as File).name).toBe('logo.png');
    expect(req.signal.aborted).toBe(false);
    controller.abort();
    expect(req.signal.aborted).toBe(true);
  });

  it.each([
    ['apiFetch', () => apiFetch('/x')],
    [
      'apiResult',
      () =>
        apiResult(createApi<paths>().GET('/api/things/{id}', { params: { path: { id: '1' } } })),
    ],
  ] as const)('%s preserves response headers across 201, 204, and 429', async (_name, call) => {
    for (const [status, ok, header, value] of [
      [201, true, 'Location', '/api/things/1'],
      [204, true, 'X-Request-Id', 'empty-body'],
      [429, false, 'Retry-After', '60'],
    ] as const) {
      stubFetch(status, status === 204 ? undefined : {}, { [header]: value });
      const result = await call();
      expect(result).toMatchObject({ ok, status });
      expect(result.headers).toBeInstanceOf(Headers);
      expect(result.headers.get(header)).toBe(value);
    }
  });

  it('handles non-JSON errors, stream read failure, and network failure', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('boom', { status: 500 })),
    );
    expect(await apiFetch('/x')).toMatchObject({ ok: false, status: 500, error: 'boom' });

    const broken = new Response('{}', { status: 200 });
    vi.spyOn(broken, 'text').mockRejectedValue(new TypeError('stream interrupted'));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(broken));
    expect(await apiFetch('/x')).toMatchObject({ ok: false, status: 0, data: null });

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    const failed = await apiResult(
      createApi<paths>().GET('/api/things/{id}', { params: { path: { id: '1' } } }),
    );
    expect(failed).toMatchObject({ ok: false, status: 0, data: null, detail: null });
    expect([...failed.headers]).toEqual([]);
  });
});
