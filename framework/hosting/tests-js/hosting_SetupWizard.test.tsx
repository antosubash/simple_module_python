import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

import { ConnectionList } from '../simple_module_hosting/setup_wizard/components/ConnectionList';
import { StepForm } from '../simple_module_hosting/setup_wizard/components/StepForm';
import Wizard from '../simple_module_hosting/setup_wizard/pages/Wizard';

const { page } = vi.hoisted(() => ({ page: { props: {} } }));
vi.mock('@inertiajs/react', () => ({
  usePage: () => page,
  Head: () => null,
}));

function stub(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const action = {
  submitLabel: 'Create admin',
  fields: [
    {
      name: 'email',
      label: 'Email',
      type: 'text',
      required: false,
      autocomplete: '',
      minLength: null,
    },
    {
      name: 'note',
      label: 'Note',
      type: 'text',
      required: false,
      autocomplete: '',
      minLength: null,
    },
  ],
};

describe('Wizard', () => {
  it('heads the combined card with the administrator action while listing both setup steps', () => {
    page.props = {
      checks: [],
      csrfToken: 't',
      steps: [
        {
          id: 'host.migrations',
          title: 'Apply database migrations',
          description: 'Bring the database schema up to date.',
          complete: false,
          action: {
            ...action,
            title: 'Create an administrator',
            description: 'An account to manage this install. The database will be set up first.',
            submitLabel: 'Set up install',
          },
        },
        {
          id: 'users.administrator',
          title: 'Create an administrator',
          description: 'An account to manage this install.',
          complete: false,
          action: null,
        },
      ],
    };
    render(<Wizard />);
    expect(screen.getByRole('heading', { name: 'Create an administrator' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Apply database migrations' })).toBeNull();
    expect(screen.getByText('Apply database migrations')).toBeInTheDocument();
    expect(screen.getByText(/The database will be set up first\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Set up install' })).toBeInTheDocument();
  });
});

describe('StepForm', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('visits the remaining step when migration succeeded but its follow-up failed', async () => {
    const location = { href: '' };
    vi.stubGlobal(
      'window',
      new Proxy(window, {
        get: (target, key) => (key === 'location' ? location : Reflect.get(target, key)),
      }),
    );
    stub(200, { redirect: '/setup' });
    render(<StepForm stepId="host.migrations" action={action} csrfToken="t" />);
    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);
    await waitFor(() => expect(location.href).toBe('/setup'));
  });

  it('shows the recovery error on the remaining form', () => {
    render(
      <StepForm
        stepId="users.administrator"
        action={action}
        csrfToken="t"
        initialError="Migrations applied. Could not complete this step. Please try again."
      />,
    );
    expect(screen.getByText(/Migrations applied/)).toBeInTheDocument();
  });

  it('POSTs the fields as JSON with the page-prop CSRF token', async () => {
    const fetchMock = stub(200, {});
    render(<StepForm stepId="admin user" action={action} csrfToken="page-token" />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [req] = fetchMock.mock.calls[0] as unknown as [Request];
    expect(req.method).toBe('POST');
    expect(new URL(req.url).pathname).toBe('/setup/steps/admin%20user');
    expect(req.headers.get('X-CSRF-Token')).toBe('page-token');
    expect(req.headers.get('Accept')).toBe('application/json');
    expect(await req.json()).toEqual({ email: 'a@b.co', note: null });
  });

  it('joins the messages of a 422 detail list without field locs', async () => {
    stub(422, { detail: [{ msg: 'too short' }, { msg: 'bad address' }] });
    render(<StepForm stepId="s" action={action} csrfToken="t" />);
    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('too short; bad address');
  });

  it('places field-level 422 errors beneath the matching input with aria-invalid and aria-describedby', async () => {
    stub(422, {
      detail: [
        {
          loc: ['body', 'email'],
          msg: 'value is not a valid email address',
          type: 'value_error',
        },
        { loc: ['body', 'other'], msg: 'unexpected form error', type: 'value_error' },
      ],
    });
    render(<StepForm stepId="s" action={action} csrfToken="t" />);
    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);

    const emailInput = screen.getByLabelText('Email');
    await waitFor(() => expect(emailInput).toHaveAttribute('aria-invalid', 'true'));
    expect(emailInput).toHaveAttribute('aria-describedby', 'setup-s-email-error');
    expect(document.getElementById('setup-s-email-error')).toHaveTextContent(
      'value is not a valid email address',
    );
    expect(screen.getByRole('alert')).toHaveTextContent('unexpected form error');
    expect(screen.getByLabelText('Note')).toHaveAttribute('aria-invalid', 'false');
  });

  it('focuses the first invalid input after accessible errors render and uses last-wins for repeated fields', async () => {
    stub(422, {
      detail: [
        { loc: ['body', 'email'], msg: 'first error', type: 'value_error' },
        { loc: ['body', 'email'], msg: 'final error', type: 'value_error' },
      ],
    });
    render(<StepForm stepId="s" action={action} csrfToken="t" />);
    const emailInput = screen.getByLabelText('Email');
    let invalidOnFocus: string | null = null;
    let errorOnFocus: string | null = null;
    emailInput.addEventListener('focus', () => {
      invalidOnFocus = emailInput.getAttribute('aria-invalid');
      errorOnFocus = document.getElementById('setup-s-email-error')?.textContent ?? null;
    });

    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);

    await waitFor(() => expect(emailInput).toHaveFocus());
    expect(invalidOnFocus).toBe('true');
    expect(errorOnFocus).toBe('final error');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the last nonblank message on trailing whitespace and ignores Object.prototype keys', async () => {
    const actionWithProtoKey: StepAction = {
      submitLabel: 'Create admin',
      fields: [
        {
          name: 'constructor',
          label: 'Constructor',
          type: 'text',
          required: false,
          autocomplete: '',
          minLength: null,
        },
        ...action.fields,
      ],
    };
    stub(422, {
      detail: [
        { loc: ['body', 'email'], msg: 'valid email error', type: 'value_error' },
        { loc: ['body', 'email'], msg: '   ', type: 'value_error' },
      ],
    });
    render(<StepForm stepId="s" action={actionWithProtoKey} csrfToken="t" />);
    const constructorInput = screen.getByLabelText('Constructor');
    const emailInput = screen.getByLabelText('Email');
    expect(constructorInput).toHaveAttribute('aria-invalid', 'false');

    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);
    await waitFor(() => expect(emailInput).toHaveFocus());
    expect(document.getElementById('setup-s-email-error')).toHaveTextContent('valid email error');
    expect(constructorInput).toHaveAttribute('aria-invalid', 'false');
  });

  it('disables inputs while submission is in flight', async () => {
    let resolveFetch!: (value: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      ),
    );
    render(<StepForm stepId="s" action={action} csrfToken="t" />);
    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);

    const emailInput = screen.getByLabelText('Email');
    await waitFor(() => expect(emailInput).toBeDisabled());
    resolveFetch(
      new Response(JSON.stringify({}), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await waitFor(() => expect(emailInput).toBeEnabled());
  });

  it('falls back to a translated line when the body has no detail or empty 422 details', async () => {
    for (const body of [
      null,
      { detail: [] },
      { detail: [{}] },
      { detail: [{ loc: ['body', 'email'], msg: '' }] },
      { detail: [{ loc: ['body', 'email'], msg: '   ' }] },
      { detail: [{ msg: '   ' }] },
    ]) {
      stub(body === null ? 500 : 422, body);
      const { unmount } = render(<StepForm stepId="s" action={action} csrfToken="t" />);
      fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);
      expect(await screen.findByText(keys.hosting.setup.request_failed)).toBeInTheDocument();
      expect(screen.getByLabelText('Email')).toHaveAttribute('aria-invalid', 'false');
      unmount();
    }
  });
});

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
