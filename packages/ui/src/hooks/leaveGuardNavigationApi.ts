const SETTLE_MS = 50;

type NavigationDestinationLike = { readonly url?: string };
type NavigateEventLike = Event & {
  readonly navigationType?: string;
  readonly cancelable: boolean;
  readonly hashChange?: boolean;
  readonly destination?: NavigationDestinationLike;
};
export type NavigationApi = {
  readonly currentEntry?: { readonly index?: number };
  addEventListener: (type: 'navigate', listener: (event: NavigateEventLike) => void) => void;
  removeEventListener: (type: 'navigate', listener: (event: NavigateEventLike) => void) => void;
};
type NavigationWindow = Window & {
  navigation?: Partial<NavigationApi> & { currentEntry?: { index: number } };
};
export type ApproveTraversal = (canCancel: boolean, targetUrl: string) => boolean;

export function getNavigationApi(): NavigationApi | undefined {
  const nav = (window as NavigationWindow).navigation;
  if (
    nav &&
    typeof nav.addEventListener === 'function' &&
    typeof nav.removeEventListener === 'function'
  ) {
    return nav as NavigationApi;
  }
  return undefined;
}

function isHashOnlyNavigation(fromHref: string, toHref: string, hashChange?: boolean): boolean {
  if (hashChange) return true;
  try {
    const from = new URL(fromHref);
    const to = new URL(toHref, fromHref);
    return (
      to.href !== from.href &&
      to.origin === from.origin &&
      to.pathname === from.pathname &&
      to.search === from.search
    );
  } catch {
    return false;
  }
}

export function observeNavigationApi(nav: NavigationApi, approve: ApproveTraversal) {
  let pending:
    | { fromIndex: number | undefined; fromUrl: string; hashOnly: boolean; approved: boolean }
    | undefined;
  let returning: { position: number; url: string; attempts: number } | undefined;
  let returnTimer: ReturnType<typeof setTimeout> | undefined;
  let settleTimer: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;

  const currentIndex = () => nav.currentEntry?.index;
  const finishReturn = () => {
    returning = undefined;
    clearTimeout(returnTimer);
    clearTimeout(settleTimer);
    returnTimer = undefined;
    settleTimer = undefined;
    if (disposed) window.removeEventListener('popstate', onPopState, true);
  };
  const armExpiry = () => {
    clearTimeout(returnTimer);
    returnTimer = setTimeout(() => finishReturn(), 1000);
  };
  const returnToLive = (actual: number) => {
    if (!returning) return;
    returning.attempts++;
    armExpiry();
    window.history.go(returning.position - actual);
  };

  const onNavigate = (event: NavigateEventLike) => {
    if (returning) return;
    if (event.navigationType !== 'traverse') {
      pending = undefined;
      return;
    }
    const rawTarget = event.destination?.url;
    let targetUrl = window.location.href;
    if (rawTarget) {
      try {
        targetUrl = new URL(rawTarget, window.location.href).href;
      } catch {
        targetUrl = rawTarget;
      }
    }
    const fromUrl = window.location.href;
    const hashOnly = isHashOnlyNavigation(fromUrl, targetUrl, event.hashChange);
    if (hashOnly) {
      pending = { fromIndex: currentIndex(), fromUrl, hashOnly: true, approved: false };
      return;
    }
    if (event.cancelable) {
      if (!approve(true, targetUrl)) {
        pending = undefined;
        event.preventDefault();
        return;
      }
      pending = { fromIndex: currentIndex(), fromUrl, hashOnly: false, approved: true };
      return;
    }
    // Non-cancelable traverse: cross-document unloads never fire popstate;
    // same-document toolbar traversals do, so record the live entry for fallback.
    pending = { fromIndex: currentIndex(), fromUrl, hashOnly: false, approved: false };
  };

  const onPopState = (event: PopStateEvent) => {
    const actual = currentIndex();
    const url = window.location.href;
    if (returning) {
      if (actual === returning.position && url === returning.url) {
        finishReturn();
        event.stopImmediatePropagation();
        return;
      }
      if (actual !== undefined && actual !== returning.position && returning.attempts < 5) {
        event.stopImmediatePropagation();
        armExpiry();
        clearTimeout(settleTimer);
        settleTimer = setTimeout(() => {
          if (!returning) return;
          const now = currentIndex();
          if (now === returning.position) finishReturn();
          else if (now !== undefined) returnToLive(now);
        }, SETTLE_MS);
        return;
      }
      finishReturn();
      return;
    }
    const info = pending;
    pending = undefined;
    if (!info) return;
    if (info.hashOnly) {
      // Inertia would otherwise remount a remembered page for a hash traversal.
      event.stopImmediatePropagation();
      return;
    }
    if (info.approved) return;
    // Non-cancelable same-document traverse: confirm and return to the live entry on Cancel.
    const canCancel =
      info.fromIndex !== undefined && actual !== undefined && actual !== info.fromIndex;
    if (
      !approve(canCancel, url) &&
      canCancel &&
      info.fromIndex !== undefined &&
      actual !== undefined
    ) {
      event.stopImmediatePropagation();
      returning = { position: info.fromIndex, url: info.fromUrl, attempts: 0 };
      returnToLive(actual);
    }
  };

  nav.addEventListener('navigate', onNavigate);
  window.addEventListener('popstate', onPopState, true);
  return () => {
    disposed = true;
    nav.removeEventListener('navigate', onNavigate);
    if (!returning) window.removeEventListener('popstate', onPopState, true);
  };
}
