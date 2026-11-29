import { createRef } from 'react';
import { vi } from 'vitest';
import { useLeaveGuard } from './useLeaveGuard';

export const MESSAGE = 'You have unsaved changes.';

export function Harness({
  dirty,
  saving,
  allowVisit,
}: {
  dirty: boolean;
  saving: { current: boolean };
  allowVisit?: Parameters<typeof useLeaveGuard>[3];
}) {
  useLeaveGuard(dirty, MESSAGE, saving, allowVisit);
  return null;
}

export function saveFlag(value = false) {
  const ref = createRef<boolean>() as { current: boolean };
  ref.current = value;
  return ref;
}

// Deterministic same-document history: go is asynchronous, push truncates the
// forward stack, and replace overwrites the whole state just as Inertia does.
export function installHistory() {
  const replace = window.history.replaceState.bind(window.history);
  const entries = [{ state: null as unknown, url: new URL('/initial', location.href).href }];
  let position = 0;
  replace(null, '', '/initial');
  const show = () => replace(entries[position].state, '', entries[position].url);
  const go = (delta = 0) => {
    queueMicrotask(() => {
      const target = position + delta;
      if (!delta || target < 0 || target >= entries.length) return;
      position = target;
      show();
      window.dispatchEvent(new PopStateEvent('popstate', { state: entries[position].state }));
    });
  };
  vi.spyOn(window.history, 'go').mockImplementation(go);
  vi.spyOn(window.history, 'back').mockImplementation(() => go(-1));
  vi.spyOn(window.history, 'forward').mockImplementation(() => go(1));
  const push: History['pushState'] = (state, _, url) => {
    entries.splice(++position, entries.length, {
      state: structuredClone(state),
      url: new URL(url ?? window.location.href, window.location.href).href,
    });
    show();
  };
  vi.spyOn(window.history, 'pushState').mockImplementation(push);
  vi.spyOn(window.history, 'replaceState').mockImplementation((state, _, url) => {
    entries[position] = {
      state: structuredClone(state),
      url: new URL(url ?? window.location.href, window.location.href).href,
    };
    show();
  });
  return {
    entries,
    get position() {
      return position;
    },
    // Native hash navigation copies state, then emits popstate/hashchange.
    hash(hash: string, state: unknown = window.history.state) {
      const oldURL = window.location.href;
      push(state, '', hash);
      window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
      window.dispatchEvent(
        new HashChangeEvent('hashchange', { oldURL, newURL: window.location.href }),
      );
    },
    navigation() {
      vi.stubGlobal('navigation', {
        get currentEntry() {
          return { index: position };
        },
      });
    },
  };
}

export type NavigateEventInit = {
  navigationType: 'push' | 'replace' | 'reload' | 'traverse';
  cancelable?: boolean;
  hashChange?: boolean;
  destinationUrl: string;
};

export function createNavigateEvent(init: NavigateEventInit) {
  const event = new Event('navigate', { cancelable: init.cancelable ?? true });
  Object.defineProperties(event, {
    navigationType: { value: init.navigationType },
    hashChange: { value: init.hashChange ?? false },
    destination: { value: { url: new URL(init.destinationUrl, window.location.href).href } },
  });
  return event;
}

export function installNavigationApi(options?: { cancelableTraverse?: boolean }) {
  const target = new EventTarget();
  const base = installHistory();
  const rawGo = vi.mocked(window.history.go).getMockImplementation();
  let navIndex = 0;
  let cancelable = options?.cancelableTraverse ?? true;

  const nav = {
    get currentEntry() {
      return { index: navIndex, url: window.location.href };
    },
    addEventListener: vi.fn(target.addEventListener.bind(target)),
    removeEventListener: vi.fn(target.removeEventListener.bind(target)),
    dispatchEvent: target.dispatchEvent.bind(target),
  };
  vi.stubGlobal('navigation', nav);

  const origPush = vi.mocked(window.history.pushState).getMockImplementation();
  vi.mocked(window.history.pushState).mockImplementation((state, title, url) => {
    origPush?.(state, title, url);
    navIndex = base.position;
  });
  const goWithNavigate = (delta = 0) => {
    queueMicrotask(() => {
      const targetPos = base.position + delta;
      if (!delta || targetPos < 0 || targetPos >= base.entries.length) return;
      const destUrl = base.entries[targetPos].url;
      const from = new URL(window.location.href);
      const to = new URL(destUrl);
      const hashChange =
        to.href !== from.href &&
        to.origin === from.origin &&
        to.pathname === from.pathname &&
        to.search === from.search;
      const event = createNavigateEvent({
        navigationType: 'traverse',
        cancelable,
        hashChange,
        destinationUrl: destUrl,
      });
      const allowed = nav.dispatchEvent(event);
      if (!allowed) return;
      navIndex = targetPos;
      rawGo?.(delta);
    });
  };
  vi.mocked(window.history.go).mockImplementation(goWithNavigate);
  vi.mocked(window.history.back).mockImplementation(() => goWithNavigate(-1));
  vi.mocked(window.history.forward).mockImplementation(() => goWithNavigate(1));

  return {
    base,
    nav,
    setCancelable(value: boolean) {
      cancelable = value;
    },
    dispatch(init: NavigateEventInit) {
      const event = createNavigateEvent(init);
      nav.dispatchEvent(event);
      return event;
    },
  };
}
