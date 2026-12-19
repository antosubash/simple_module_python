/** Inertia visits, beforeunload, and browser history cancellation with unsaved changes. */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { Harness, installHistory, MESSAGE, saveFlag } from './leaveGuardHistoryTestUtils';
import type { useLeaveGuard } from './useLeaveGuard';

const handlers: Array<(e: { detail: { visit: { prefetch: boolean } } }) => boolean> = [];
const stopListening = vi.fn();
vi.mock('@inertiajs/react', () => ({
  router: {
    on: (_e: string, h: (e: { detail: { visit: { prefetch: boolean } } }) => boolean) => {
      handlers.push(h);
      return stopListening;
    },
  },
}));

let confirm: ReturnType<typeof vi.fn>;
let history: ReturnType<typeof installHistory>;
let restore: ReturnType<typeof vi.fn>;
const state = (url: string) => ({ page: { url, props: { name: 'Saved' } } });
const settle = () => act(async () => {});

beforeEach(() => {
  handlers.length = 0;
  stopListening.mockClear();
  confirm = vi.fn(() => true);
  vi.stubGlobal('confirm', confirm);
  history = installHistory();
  restore = vi.fn();
  window.addEventListener('popstate', restore);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.removeEventListener('popstate', restore);
  cleanup();
  vi.restoreAllMocks();
});

function edit(allowVisit?: Parameters<typeof useLeaveGuard>[3]) {
  const saving = saveFlag();
  const form = (d: boolean) => (
    <StrictMode>
      <Harness dirty={d} saving={saving} allowVisit={allowVisit} />
      <input aria-label="Name" defaultValue="Saved" />
    </StrictMode>
  );
  const view = render(form(false));
  window.history.replaceState(state('/a'), '', '/a');
  window.history.pushState(state('/b'), '', '/b');
  window.history.pushState(state('/c'), '', '/c');
  view.rerender(form(true));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Draft' } });
  return { ...view, saving, clean: () => view.rerender(form(false)) };
}
const expectDraft = () => {
  expect(screen.getByRole('textbox')).toHaveValue('Draft');
  expect(restore).not.toHaveBeenCalled();
};

describe('visit, unload, and history traversal guards', () => {
  test('registers only when dirty, exempts saving/prefetch/allowVisit, and cancels beforeunload', () => {
    const allowVisit = vi.fn(() => true);
    const { rerender, unmount } = render(
      <Harness dirty={false} saving={saveFlag()} allowVisit={allowVisit} />,
    );
    expect(handlers).toHaveLength(0);
    const cleanUnload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(cleanUnload);
    expect(cleanUnload.defaultPrevented).toBe(false);

    rerender(<Harness dirty={true} saving={saveFlag()} allowVisit={allowVisit} />);
    expect([
      handlers[0]({ detail: { visit: { prefetch: true } } }),
      handlers[0]({ detail: { visit: { prefetch: false } } }),
    ]).toEqual([true, true]);
    expect(confirm).not.toHaveBeenCalled();

    allowVisit.mockReturnValue(false);
    confirm.mockReturnValue(false);
    expect(handlers[0]({ detail: { visit: { prefetch: false } } })).toBe(false);
    expect(confirm).toHaveBeenCalledWith(MESSAGE);
    const dirtyUnload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(dirtyUnload);
    expect(dirtyUnload.defaultPrevented).toBe(true);

    rerender(<Harness dirty={false} saving={saveFlag()} />);
    expect(stopListening).toHaveBeenCalledTimes(1);
    rerender(<Harness dirty={true} saving={saveFlag(true)} />);
    expect(handlers[1]({ detail: { visit: { prefetch: false } } })).toBe(true);
    unmount();
    expect(stopListening).toHaveBeenCalledTimes(2);
    vi.stubGlobal('window', undefined);
    expect(renderToString(<Harness dirty={true} saving={saveFlag()} />)).toBe('');
  });

  test.each([-1, -2])('cancel Back %s preserves entry, stack, and draft', async (delta) => {
    edit();
    const entries = structuredClone(history.entries);
    confirm.mockReturnValue(false);
    window.history.go(delta);
    await settle();
    expect([confirm.mock.calls.length, history.position, window.history.scrollRestoration]).toEqual(
      [1, 2, 'manual'],
    );
    expect(history.entries).toEqual(entries);
    expectDraft();
  });

  test('cancel Forward preserves stack and replaceState retains remembered state', async () => {
    const allowVisit = vi.fn(() => true);
    edit(allowVisit);
    const live = {
      page: { ...state('/c?tab=mail').page, rememberedState: { form: { name: 'Draft' } } },
      documentScrollPosition: { top: 321, left: 12 },
    };
    window.history.replaceState(live, '', '/c?tab=mail');
    document.dispatchEvent(new CustomEvent('inertia:finish'));
    confirm.mockReturnValue(false);
    window.history.back();
    await settle();
    expect(window.history.state).toMatchObject(live);
    expectDraft();

    confirm.mockReturnValue(true);
    window.history.back();
    await settle();
    restore.mockClear();
    confirm.mockClear().mockReturnValue(false);
    const entries = structuredClone(history.entries);
    window.history.forward();
    await settle();
    expect([allowVisit.mock.calls.length, history.position]).toEqual([0, 1]);
    expect(history.entries).toEqual(entries);
    expectDraft();
  });

  test('hash navigation never prompts while path change still does (including Navigation API)', async () => {
    history.navigation();
    edit();
    history.hash('#one', null);
    history.hash('#two', null);
    window.history.back();
    await settle();
    window.history.forward();
    await settle();
    expect(confirm).not.toHaveBeenCalled();
    restore.mockClear();
    confirm.mockReturnValue(false);
    window.history.go(-3);
    await settle();
    expect(history.position).toBe(4);
    expectDraft();
  });

  test.each(['clean', 'saving', 'unmount', 'confirm'])(
    '%s allows traversal and restores state',
    async (mode) => {
      window.history.scrollRestoration = 'auto';
      const push = window.history.pushState;
      const view = edit();
      if (mode === 'clean') view.clean();
      if (mode === 'saving') view.saving.current = true;
      if (mode === 'unmount') view.unmount();
      window.history.back();
      await settle();
      expect([history.position, restore.mock.calls.length, confirm.mock.calls.length]).toEqual([
        1,
        1,
        mode === 'confirm' ? 1 : 0,
      ]);
      if (mode === 'clean' || mode === 'unmount')
        expect(window.history.scrollRestoration).toBe('auto');
      if (mode === 'unmount') expect(window.history.pushState).toBe(push);
    },
  );

  test.each(['recovery', 'post', 'otherUrl'])(
    'approved refetch is one-use and scoped: %s',
    async (mode) => {
      edit();
      const before = handlers[handlers.length - 1];
      window.history.back();
      await settle();
      const visit = {
        prefetch: false,
        url: new URL(
          mode === 'otherUrl' ? '/unrelated' : window.location.href,
          window.location.origin,
        ),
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

  test('unknown pre-hook target allows traversal and multi-guard cleanup restores', async () => {
    window.history.pushState(state('/older'), '', '/older');
    const v1 = edit();
    confirm.mockReturnValue(false);
    window.history.go(-3);
    await settle();
    expect([confirm.mock.calls.length, history.position, restore.mock.calls.length]).toEqual([
      0, 0, 1,
    ]);
    v1.unmount();

    const views = [
      render(<Harness dirty={true} saving={saveFlag()} />),
      render(<Harness dirty={true} saving={saveFlag()} />),
    ];
    window.history.pushState(['value'], '', '/other');
    expect(window.history.state).toEqual(['value']);
    views[0].unmount();
    expect(window.history.scrollRestoration).toBe('manual');
    views[1].unmount();
    expect(window.history.scrollRestoration).toBe('auto');
  });

  test('mixed clean/dirty guards, current-entry popstate, and queued remember writes during Cancel', async () => {
    const mixed = [
      render(<Harness dirty={false} saving={saveFlag()} />),
      render(<Harness dirty={true} saving={saveFlag()} />),
    ];
    window.history.replaceState({ page: 'a' }, '', '/a');
    window.history.pushState({ page: 'b' }, '', '/b');
    window.history.pushState({ page: 'c' }, '', '/c');

    // A popstate already at the current entry must never call history.go(0).
    vi.mocked(window.history.go).mockClear();
    confirm.mockReturnValue(false);
    window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
    expect(confirm).not.toHaveBeenCalled();
    expect(window.history.go).not.toHaveBeenCalled();

    // A queued replaceState during Cancel must not relabel the rejected entry.
    confirm.mockReturnValue(false).mockImplementationOnce(() => {
      queueMicrotask(() => window.history.replaceState({ page: 'b', remembered: 'draft' }, ''));
      return false;
    });
    window.history.back();
    await settle();
    expect(history.position).toBe(2);
    window.history.back();
    await settle();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(history.position).toBe(2);
    for (const v of mixed) v.unmount();
  });

  test('Navigation API positions allow returning from pre-hook entry', async () => {
    history.navigation();
    window.history.pushState(state('/older'), '', '/older');
    edit();
    const entries = structuredClone(history.entries);
    confirm.mockReturnValue(false);
    window.history.go(-3);
    await settle();
    expect([history.position, history.entries]).toEqual([3, entries]);
    expectDraft();
  });
});
