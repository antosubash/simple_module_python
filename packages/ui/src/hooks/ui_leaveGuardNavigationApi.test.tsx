/** Navigation API navigate-event interception prevents same-document traversals before popstate. */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Harness, installNavigationApi, MESSAGE, saveFlag } from './leaveGuardHistoryTestUtils';

const beforeHandlers: Array<(event: { detail: { visit: Record<string, unknown> } }) => boolean> =
  [];
const stopListening = vi.fn();

vi.mock('@inertiajs/react', () => ({
  router: {
    on: (
      _event: string,
      handler: (event: { detail: { visit: Record<string, unknown> } }) => boolean,
    ) => {
      beforeHandlers.push(handler);
      return stopListening;
    },
  },
}));

let confirm: ReturnType<typeof vi.fn>;
let restore: ReturnType<typeof vi.fn>;
let env: ReturnType<typeof installNavigationApi>;
const settle = () => act(async () => {});

beforeEach(() => {
  beforeHandlers.length = 0;
  stopListening.mockClear();
  confirm = vi.fn(() => true);
  vi.stubGlobal('confirm', confirm);
  env = installNavigationApi();
  restore = vi.fn();
  window.addEventListener('popstate', restore);
});

afterEach(() => {
  cleanup();
  window.removeEventListener('popstate', restore);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function edit() {
  const saving = saveFlag();
  const form = (dirty: boolean) => (
    <StrictMode>
      <Harness dirty={dirty} saving={saving} />
      <input aria-label="Name" defaultValue="Saved" />
    </StrictMode>
  );
  const view = render(form(false));
  window.history.replaceState({ page: 'a' }, '', '/a');
  window.history.pushState({ page: 'b' }, '', '/b');
  window.history.pushState({ page: 'c' }, '', '/c');
  view.rerender(form(true));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Draft' } });
  return { ...view, saving, clean: () => view.rerender(form(false)) };
}

test('cancelable traverse + Cancel prevents default before index or popstate changes', async () => {
  edit();
  confirm.mockReturnValue(false);
  const indexBefore = env.nav.currentEntry.index;
  window.history.back();
  await settle();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(confirm).toHaveBeenCalledWith(MESSAGE);
  expect(env.nav.currentEntry.index).toBe(indexBefore);
  expect(window.location.pathname).toBe('/c');
  expect(restore).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Draft');
});

test('three queued Backs all cancelled stay on live entry without popstate or index drift', async () => {
  edit();
  confirm.mockReturnValue(false);
  const indexBefore = env.nav.currentEntry.index;
  window.history.back();
  window.history.back();
  window.history.back();
  await settle();
  expect(confirm).toHaveBeenCalledTimes(3);
  expect(env.nav.currentEntry.index).toBe(indexBefore);
  expect(window.location.pathname).toBe('/c');
  expect(restore).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Draft');
});

test('non-cancelable same-document traverse falls back to popstate and returns on Cancel', async () => {
  edit();
  confirm.mockReturnValue(false);
  env.setCancelable(false);
  const indexBefore = env.nav.currentEntry.index;
  window.history.back();
  await settle();
  await settle();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(env.nav.currentEntry.index).toBe(indexBefore);
  expect(window.location.pathname).toBe('/c');
  expect(restore).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Draft');
});

test('cancelable traverse + Confirm proceeds once with no double-prompt on popstate', async () => {
  edit();
  confirm.mockReturnValue(true);
  window.history.back();
  await settle();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(window.location.pathname).toBe('/b');
  expect(restore).toHaveBeenCalledTimes(1);
});

test.each(['recovery', 'post', 'otherUrl'])(
  'approved Navigation API traverse allows one scoped recovery refetch: %s',
  (mode) => {
    edit();
    const before = beforeHandlers[beforeHandlers.length - 1];
    confirm.mockReturnValue(true);
    const event = env.dispatch({ navigationType: 'traverse', destinationUrl: '/b' });
    expect(event.defaultPrevented).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(1);

    const visit = {
      prefetch: false,
      url: new URL(mode === 'otherUrl' ? '/unrelated' : '/b', window.location.origin),
      method: mode === 'post' ? 'post' : 'get',
      replace: true,
      preserveState: true,
      preserveScroll: true,
    };
    confirm.mockReturnValue(false);
    expect(before({ detail: { visit } })).toBe(mode === 'recovery');
    expect(confirm).toHaveBeenCalledTimes(mode === 'recovery' ? 1 : 2);
    expect(before({ detail: { visit } })).toBe(false);
  },
);

test('approved recovery refetch suppresses duplicate beforeunload on 409 reload until finish', () => {
  edit();
  const before = beforeHandlers[beforeHandlers.length - 1];
  confirm.mockReturnValue(true);
  env.dispatch({ navigationType: 'traverse', destinationUrl: '/b' });

  const recoveryVisit = {
    prefetch: false,
    url: new URL('/b', window.location.origin),
    method: 'get',
    replace: true,
    preserveState: true,
    preserveScroll: true,
  };
  expect(before({ detail: { visit: recoveryVisit } })).toBe(true);

  const reloadUnload = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(reloadUnload);
  expect(reloadUnload.defaultPrevented).toBe(false);

  document.dispatchEvent(new CustomEvent('inertia:finish'));
  const laterUnload = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(laterUnload);
  expect(laterUnload.defaultPrevented).toBe(true);
});

test('committed hash-only traverse never prompts and blocks popstate from reaching Inertia', async () => {
  edit();
  confirm.mockReturnValue(false);
  window.history.pushState({ page: 'c' }, '', '/c#section');
  window.history.back();
  await settle();
  expect(confirm).not.toHaveBeenCalled();
  expect(window.location.pathname).toBe('/c');
  expect(window.location.hash).toBe('');
  expect(restore).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Draft');
});

test.each(['push', 'replace', 'reload'] as const)(
  'non-traverse navigationType %s is ignored',
  (navigationType) => {
    edit();
    confirm.mockReturnValue(false);
    const event = env.dispatch({ navigationType, destinationUrl: '/other' });
    expect(event.defaultPrevented).toBe(false);
    expect(confirm).not.toHaveBeenCalled();
  },
);

test('non-cancelable cross-document traverse does not prompt in navigate', () => {
  edit();
  confirm.mockReturnValue(false);
  const event = env.dispatch({
    navigationType: 'traverse',
    cancelable: false,
    destinationUrl: '/external',
  });
  expect(event.defaultPrevented).toBe(false);
  expect(confirm).not.toHaveBeenCalled();
});

test.each(['clean', 'saving', 'unmount'])(
  '%s allows traverse without prompting and cleans up navigate listener on unmount',
  (mode) => {
    const view = edit();
    confirm.mockReturnValue(false);
    if (mode === 'clean') view.clean();
    if (mode === 'saving') view.saving.current = true;
    if (mode === 'unmount') view.unmount();
    const event = env.dispatch({ navigationType: 'traverse', destinationUrl: '/b' });
    expect(event.defaultPrevented).toBe(false);
    expect(confirm).not.toHaveBeenCalled();
    if (mode === 'unmount') {
      expect(env.nav.removeEventListener).toHaveBeenCalledWith('navigate', expect.any(Function));
    }
  },
);

test('does not monkey-patch history.pushState or replaceState when Navigation API is active', () => {
  const pushBefore = window.history.pushState;
  const replaceBefore = window.history.replaceState;
  const view = render(<Harness dirty={true} saving={saveFlag()} />);
  expect(window.history.pushState).toBe(pushBefore);
  expect(window.history.replaceState).toBe(replaceBefore);
  view.unmount();
});

test('a dirty guard blocks traverse even when an earlier guard is clean', () => {
  render(<Harness dirty={false} saving={saveFlag()} />);
  render(<Harness dirty={true} saving={saveFlag()} />);
  confirm.mockReturnValue(false);
  const event = env.dispatch({ navigationType: 'traverse', destinationUrl: '/b' });
  expect(event.defaultPrevented).toBe(true);
  expect(confirm).toHaveBeenCalledTimes(1);
});
