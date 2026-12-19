/** History return queue corrections and Navigation API navigate-event interception. */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import {
  Harness,
  installHistory,
  installNavigationApi,
  MESSAGE,
  saveFlag,
} from './leaveGuardHistoryTestUtils';

const beforeHandlers: Array<(e: { detail: { visit: Record<string, unknown> } }) => boolean> = [];
vi.mock('@inertiajs/react', () => ({
  router: {
    on: (_e: string, h: (e: { detail: { visit: Record<string, unknown> } }) => boolean) => {
      beforeHandlers.push(h);
      return () => {};
    },
  },
}));

let confirm: ReturnType<typeof vi.fn>;
let restore: ReturnType<typeof vi.fn>;
beforeEach(() => {
  beforeHandlers.length = 0;
  confirm = vi.fn(() => false);
  vi.stubGlobal('confirm', confirm);
  restore = vi.fn();
  window.addEventListener('popstate', restore);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.removeEventListener('popstate', restore);
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('history return queue corrections', () => {
  let history: ReturnType<typeof installHistory>;
  const settle = () => act(() => vi.advanceTimersByTimeAsync(200));
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    history = installHistory();
  });
  function edit() {
    const view = render(
      <>
        <Harness dirty={true} saving={saveFlag()} />
        <input aria-label="Name" defaultValue="Draft" />
      </>,
    );
    window.history.replaceState({ page: 'a' }, '', '/a');
    for (const p of ['b', 'c', 'd']) window.history.pushState({ page: p }, '', `/${p}`);
    return view;
  }

  test.each([false, true])(
    'queued rejected Backs and Forward history settle on live entry (NavAPI: %s)',
    async (navigation) => {
      if (navigation) history.navigation();
      edit();
      const entries = structuredClone(history.entries);
      window.history.back();
      window.history.back();
      window.history.back();
      await settle();
      expect([history.position, window.location.pathname, restore.mock.calls.length]).toEqual([
        3,
        '/d',
        0,
      ]);
      expect(history.entries).toEqual(entries);
      expect(screen.getByRole('textbox')).toHaveValue('Draft');
      for (const p of ['e', 'f', 'g']) window.history.pushState({ page: p }, '', `/${p}`);
      confirm.mockImplementation(() => true);
      window.history.go(-3);
      await settle();
      restore.mockClear();
      confirm.mockImplementation(() => false);
      window.history.back();
      window.history.back();
      await settle();
      expect([window.location.pathname, restore.mock.calls.length]).toEqual(['/d', 0]);
    },
  );

  test('missing return releases capture listener on unmount and timeout', async () => {
    const remove = vi.spyOn(window, 'removeEventListener');
    const view = edit();
    vi.mocked(window.history.go).mockImplementation(() => {});
    window.history.back();
    await settle();
    view.unmount();
    vi.runAllTimers();
    try {
      expect(remove.mock.calls.some(([t, , c]) => t === 'popstate' && c)).toBe(true);
      window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
      expect(restore).toHaveBeenCalledTimes(1);
    } finally {
      window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
    }
  });

  test('unknown return allows traversal', async () => {
    edit();
    confirm.mockImplementationOnce(() => {
      history.entries[3].state = null;
      return false;
    });
    window.history.back();
    await settle();
    expect(restore).toHaveBeenCalledTimes(1);
  });

  test('foreign-URL return allows through', async () => {
    edit();
    confirm.mockImplementationOnce(() => {
      history.entries[3].url = new URL('/foreign', location.href).href;
      return false;
    });
    window.history.back();
    await settle();
    expect([window.location.pathname, restore.mock.calls.length]).toEqual(['/foreign', 1]);
  });

  test('return corrections are bounded and keep form guarded', async () => {
    edit();
    vi.mocked(window.history.go).mockImplementation(() => {
      queueMicrotask(() =>
        window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state })),
      );
    });
    window.history.back();
    await settle();
    expect(vi.mocked(window.history.go).mock.calls.length).toBeLessThanOrEqual(8);
    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
  });
});

describe('Navigation API navigate-event interception', () => {
  let env: ReturnType<typeof installNavigationApi>;
  const settle = () => act(async () => {});
  beforeEach(() => {
    confirm = vi.fn(() => true);
    vi.stubGlobal('confirm', confirm);
    env = installNavigationApi();
  });
  function edit() {
    const saving = saveFlag();
    const form = (d: boolean) => (
      <StrictMode>
        <Harness dirty={d} saving={saving} />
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

  test('cancelable and non-cancelable traverses handle Cancel and Confirm cleanly', async () => {
    edit();
    confirm.mockReturnValue(false);
    const idx = env.nav.currentEntry.index;
    window.history.back();
    window.history.back();
    await settle();
    expect([
      confirm.mock.calls[0][0],
      env.nav.currentEntry.index,
      restore.mock.calls.length,
    ]).toEqual([MESSAGE, idx, 0]);
    env.setCancelable(false);
    window.history.back();
    await settle();
    await settle();
    expect([env.nav.currentEntry.index, restore.mock.calls.length]).toEqual([idx, 0]);
    env.setCancelable(true);
    confirm.mockReturnValue(true);
    window.history.back();
    await settle();
    expect([window.location.pathname, restore.mock.calls.length]).toEqual(['/b', 1]);
  });

  test.each(['recovery', 'post', 'otherUrl'])(
    'approved traverse allows scoped recovery refetch: %s',
    (mode) => {
      edit();
      const before = beforeHandlers[beforeHandlers.length - 1];
      confirm.mockReturnValue(true);
      expect(
        env.dispatch({ navigationType: 'traverse', destinationUrl: '/b' }).defaultPrevented,
      ).toBe(false);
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
      if (mode === 'recovery') {
        const u = new Event('beforeunload', { cancelable: true });
        window.dispatchEvent(u);
        expect(u.defaultPrevented).toBe(false);
        document.dispatchEvent(new CustomEvent('inertia:finish'));
        const after = new Event('beforeunload', { cancelable: true });
        window.dispatchEvent(after);
        expect(after.defaultPrevented).toBe(true);
      }
      expect(before({ detail: { visit } })).toBe(false);
    },
  );

  test('ignores hash-only, non-traverse, cross-document, and clean/unmounted traversals', async () => {
    const pushBefore = window.history.pushState;
    const view = edit();
    expect(window.history.pushState).toBe(pushBefore);
    confirm.mockReturnValue(false);
    window.history.pushState({ page: 'c' }, '', '/c#section');
    window.history.back();
    await settle();
    expect(confirm).not.toHaveBeenCalled();
    for (const navigationType of ['push', 'replace', 'reload'] as const)
      expect(env.dispatch({ navigationType, destinationUrl: '/other' }).defaultPrevented).toBe(
        false,
      );
    expect(
      env.dispatch({ navigationType: 'traverse', cancelable: false, destinationUrl: '/external' })
        .defaultPrevented,
    ).toBe(false);
    view.clean();
    expect(
      env.dispatch({ navigationType: 'traverse', destinationUrl: '/b' }).defaultPrevented,
    ).toBe(false);
    view.unmount();
    expect(env.nav.removeEventListener).toHaveBeenCalledWith('navigate', expect.any(Function));
  });

  test('a dirty guard still blocks navigate traverse when an earlier guard is clean', async () => {
    const clean = render(<Harness dirty={false} saving={saveFlag()} />);
    const dirty = render(<Harness dirty={true} saving={saveFlag()} />);
    window.history.replaceState({ page: 'a' }, '', '/a');
    window.history.pushState({ page: 'b' }, '', '/b');
    confirm.mockReturnValue(false);
    const idx = env.nav.currentEntry.index;
    window.history.back();
    await settle();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(env.nav.currentEntry.index).toBe(idx);
    expect(window.location.pathname).toBe('/b');
    dirty.unmount();
    clean.unmount();
  });
});
