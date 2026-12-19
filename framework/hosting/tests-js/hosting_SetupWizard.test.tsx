import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

import { StepForm, type StepAction } from '../simple_module_hosting/setup_wizard/components/StepForm';
import Wizard from '../simple_module_hosting/setup_wizard/pages/Wizard';
import { stubSetupFetch as stub } from './hosting_setup_fixtures';

const { page } = vi.hoisted(() => ({ page: { props: {} } }));
vi.mock('@inertiajs/react', () => ({
  usePage: () => page,
  Head: () => null,
}));

const field = (name: string, label: string) => ({
  name,
  label,
  type: 'text',
  required: false,
  autocomplete: '',
  minLength: null,
});

const action: StepAction = {
  submitLabel: 'Create admin',
  fields: [field('email', 'Email'), field('note', 'Note')],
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
    const [req] = fetchMock.mock.calls[0];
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
    const errorId = emailInput.getAttribute('aria-describedby')!;
    expect(errorId).toBeTruthy();
    expect(document.getElementById(errorId)).toHaveTextContent(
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
      const id = emailInput.getAttribute('aria-describedby');
      errorOnFocus = id ? (document.getElementById(id)?.textContent ?? null) : null;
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
    expect(document.getElementById(emailInput.getAttribute('aria-describedby')!)).toHaveTextContent(
      'valid email error',
    );
    expect(constructorInput).toHaveAttribute('aria-invalid', 'false');
  });

  it('handles a field named __proto__ across submission, inline error, and focus', async () => {
    const actionWithProto: StepAction = {
      submitLabel: 'Create admin',
      fields: [field('__proto__', 'Proto field')],
    };
    const fetchMock = stub(422, {
      detail: [{ loc: ['body', '__proto__'], msg: 'bad proto value', type: 'value_error' }],
    });
    render(<StepForm stepId="s" action={actionWithProto} csrfToken="t" />);
    const protoInput = screen.getByLabelText('Proto field');
    fireEvent.change(protoInput, { target: { value: 'hello' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Create admin' }).closest('form')!);

    await waitFor(() => expect(protoInput).toHaveFocus());
    expect(protoInput).toHaveAttribute('aria-invalid', 'true');
    expect(document.getElementById(protoInput.getAttribute('aria-describedby')!)).toHaveTextContent(
      'bad proto value',
    );
    const [req] = fetchMock.mock.calls[0];
    expect(await req.text()).toBe('{"__proto__":"hello"}');
  });

  it('keeps input and error IDs unique across sibling forms and colliding field names', async () => {
    const colliding: StepAction = {
      submitLabel: 'Save',
      fields: [field('email', 'Email'), field('email-error', 'Email error field')],
    };
    stub(422, {
      detail: [
        { loc: ['body', 'email'], msg: 'bad email', type: 'value_error' },
        { loc: ['body', 'email-error'], msg: 'bad twin', type: 'value_error' },
      ],
    });
    render(
      <>
        <StepForm stepId="reports.setup" action={colliding} csrfToken="t" />
        <StepForm stepId="error-reports.setup" action={colliding} csrfToken="t" />
      </>,
    );
    const buttons = screen.getAllByRole('button', { name: 'Save' });
    fireEvent.submit(buttons[0].closest('form')!);
    const [emailA, emailB] = screen.getAllByLabelText('Email');
    const [twinA] = screen.getAllByLabelText('Email error field');
    await waitFor(() => expect(emailA).toHaveFocus());
    const emailAErr = emailA.getAttribute('aria-describedby')!;
    const twinAErr = twinA.getAttribute('aria-describedby')!;
    expect(new Set([emailA.id, emailB.id, twinA.id, emailAErr, twinAErr]).size).toBe(5);
    expect(document.getElementById(emailAErr)).toHaveTextContent('bad email');
    expect(document.getElementById(twinAErr)).toHaveTextContent('bad twin');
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
