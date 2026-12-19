import { vi } from 'vitest';

export function stubSetupFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async (_req: Request) => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}
