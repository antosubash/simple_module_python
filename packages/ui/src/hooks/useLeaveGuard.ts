import type { PendingVisit } from '@inertiajs/core';
import { router } from '@inertiajs/react';
import { type RefObject, useEffect, useRef } from 'react';
import { trackLeaveGuardHistory } from './leaveGuardHistory';

let dirtyGuards = 0;
let originalScrollRestoration: History['scrollRestoration'];
let unloadApproved = false;

/**
 * Ask about unsaved changes before a request that makes this page stale, such
 * as switching organisation. True when nothing guards the page or the user agrees.
 * Leave with `leaveApproved` afterwards, so the browser does not ask again.
 */
export function confirmLeave(message: string): boolean {
  return dirtyGuards === 0 || window.confirm(message);
}

/** Load `url` without the unload warning: the user has already agreed to leave. */
export function leaveApproved(url: string): void {
  unloadApproved = true;
  // A page restored from the back/forward cache must warn again.
  window.addEventListener('pagehide', () => (unloadApproved = false), { once: true });
  window.location.assign(url);
}

/**
 * Warn before leaving a page with unsaved changes.
 *
 * `beforeunload` never fires for Inertia visits, including sidebar and Cancel
 * links, so those need a separate window.confirm prompt. Browser Back/Forward
 * restores history without Inertia's cancellable `before` event and needs its
 * own listener. Full page unloads use the browser's native warning instead.
 * Without the Navigation API, untracked entries (pre-mount or native null-state
 * hash entries) cannot be cancelled safely and are allowed without a prompt.
 * The page's own save must not trigger the Inertia or history prompt.
 *
 * @param dirty   Whether there is anything worth warning about.
 * @param message The confirm copy, already translated.
 * @param saving  Set during the page's own save; skips Inertia/history prompts,
 *   but not the browser's unload warning.
 * @param allowVisit Return true to skip the Inertia leave prompt for a visit
 *   that preserves unsaved fields. Does not bypass history or unload warnings.
 */
export function useLeaveGuard(
  dirty: boolean,
  message: string,
  saving: RefObject<boolean>,
  allowVisit?: (visit: PendingVisit) => boolean,
): void {
  const latest = useRef({ dirty, message, saving });
  latest.current = { dirty, message, saving };
  const approvedHistoryUrl = useRef<string | undefined>(undefined);
  const approvedUnload = useRef(false);
  useEffect(
    () =>
      trackLeaveGuardHistory((canCancel, targetUrl) => {
        approvedHistoryUrl.current = undefined;
        approvedUnload.current = false;
        const { dirty, message, saving } = latest.current;
        if (!canCancel || !dirty || saving.current) return true;
        if (!window.confirm(message)) return false;
        approvedHistoryUrl.current = targetUrl;
        return true;
      }),
    [],
  );
  useEffect(() => {
    if (!dirty) return;
    const clearApproval = () => {
      approvedHistoryUrl.current = undefined;
      approvedUnload.current = false;
    };
    const updates = ['inertia:navigate', 'inertia:clientVisit', 'inertia:finish'];
    for (const event of updates) document.addEventListener(event, clearApproval);
    // Suppress native scroll restoration on the rejected and return traversals.
    if (dirtyGuards++ === 0) {
      originalScrollRestoration = window.history.scrollRestoration;
      window.history.scrollRestoration = 'manual';
    }
    const warn = (event: BeforeUnloadEvent) => {
      if (approvedUnload.current || unloadApproved) return;
      event.preventDefault();
    };
    window.addEventListener('beforeunload', warn);
    const stopListening = router.on('before', ({ detail: { visit } }) => {
      const approvedUrl = approvedHistoryUrl.current;
      if (!visit.prefetch) {
        approvedHistoryUrl.current = undefined;
        approvedUnload.current = false;
      }
      if (visit.prefetch || saving.current || allowVisit?.(visit)) return true;
      // Inertia refetches invalid/old history entries after the popstate approval.
      const recoveringHistory =
        approvedUrl !== undefined &&
        approvedUrl === visit.url.href &&
        visit.method === 'get' &&
        visit.replace &&
        visit.preserveState === true &&
        visit.preserveScroll === true;
      if (recoveringHistory) {
        // Carry approval through a 409 X-Inertia-Location hard reload until inertia:finish.
        approvedUnload.current = true;
        return true;
      }
      return window.confirm(message);
    });
    return () => {
      clearApproval();
      if (--dirtyGuards === 0) window.history.scrollRestoration = originalScrollRestoration;
      for (const event of updates) document.removeEventListener(event, clearApproval);
      window.removeEventListener('beforeunload', warn);
      stopListening();
    };
  }, [dirty, message, saving, allowVisit]);
}
