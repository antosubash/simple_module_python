import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

import { ConnectionList } from '../simple_module_hosting/setup_wizard/components/ConnectionList';

function stub(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('ConnectionList', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('retests with the page-prop token and replaces the list', async () => {
    const fetchMock = stub(200, {
      checks: [{ name: 'redis', status: 'healthy', detail: 'ok' }],
    });
    render(<ConnectionList initial={[]} csrfToken="page-token" />);
    fireEvent.click(screen.getByRole('button', { name: keys.hosting.setup.connections.retest }));
    expect(await screen.findByText('redis')).toBeInTheDocument();
    const [req] = fetchMock.mock.calls[0] as unknown as [Request];
    expect(new URL(req.url).pathname).toBe('/setup/test-connections');
    expect(req.headers.get('X-CSRF-Token')).toBe('page-token');
  });

  it('shows an error line when setup finished in another tab (404)', async () => {
    stub(404, null);
    render(<ConnectionList initial={[]} csrfToken="t" />);
    fireEvent.click(screen.getByRole('button', { name: keys.hosting.setup.connections.retest }));
    expect(await screen.findByText(keys.hosting.setup.request_failed)).toBeInTheDocument();
  });

  it('humanizes known and fallback dotted connection check names', () => {
    render(
      <ConnectionList
        initial={[
          { name: 'host.database', status: 'healthy', detail: 'ok' },
          { name: 'background_tasks.redis', status: 'healthy', detail: 'ok' },
          { name: 'custom_mod.mail_relay', status: 'unhealthy', detail: 'down' },
        ]}
        csrfToken="t"
      />,
    );
    expect(screen.getByText(keys.hosting.setup.connections.names.database)).toBeInTheDocument();
    expect(screen.getByText(keys.hosting.setup.connections.names.redis)).toBeInTheDocument();
    expect(screen.getByText('Mail relay')).toBeInTheDocument();
    expect(screen.queryByText('host.database')).not.toBeInTheDocument();
    expect(screen.queryByText('background_tasks.redis')).not.toBeInTheDocument();
  });
});
