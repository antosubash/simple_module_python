import { type RefObject, useCallback, useEffect, useSyncExternalStore } from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Tailwind's `lg` breakpoint, where SidebarLayout docks the sidebar
 * (`lg:translate-x-0`) and the drawer stops being a modal.
 */
export const DESKTOP_SIDEBAR_QUERY = '(min-width: 64rem)';

const getServerDesktopSnapshot = (): boolean | null => null;

/**
 * Whether the viewport matches Tailwind's `lg` breakpoint (`DESKTOP_SIDEBAR_QUERY`).
 * Returns `null` when `window.matchMedia` is unavailable (SSR or unmocked jsdom).
 */
export function useIsDesktop(desktopQuery = DESKTOP_SIDEBAR_QUERY): boolean | null {
  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
        return () => {};
      }
      const media = window.matchMedia(desktopQuery);
      media.addEventListener('change', onStoreChange);
      return () => media.removeEventListener('change', onStoreChange);
    },
    [desktopQuery],
  );
  const getSnapshot = useCallback(
    () =>
      typeof window !== 'undefined' && typeof window.matchMedia === 'function'
        ? window.matchMedia(desktopQuery).matches
        : null,
    [desktopQuery],
  );
  return useSyncExternalStore(subscribe, getSnapshot, getServerDesktopSnapshot);
}

export interface DrawerA11yOptions {
  /** Media query where the drawer becomes non-modal; match the layout's CSS breakpoint. */
  desktopQuery?: string;
}

/** Rendered and reachable: `lg:hidden` items and `[hidden]`/`[inert]` subtrees are not. */
function isFocusable(el: HTMLElement): boolean {
  return !el.closest('[hidden], [inert]') && el.getClientRects().length > 0;
}

/**
 * Modal-dialog behaviour for the mobile sidebar drawer (WAI-ARIA dialog
 * pattern): Escape closes it, focus moves in on open and is trapped while it is
 * open, scrolling is locked, and focus returns to whatever opened it on close.
 *
 * The drawer element stays mounted (it is the static sidebar on desktop), so
 * this is a hook rather than a Dialog primitive. Crossing to the desktop
 * breakpoint closes the drawer, which releases the trap and drops the dialog
 * semantics the layout keys on `open`.
 */
export function useDrawerA11y(
  open: boolean,
  onClose: () => void,
  drawerRef: RefObject<HTMLElement | null>,
  { desktopQuery = DESKTOP_SIDEBAR_QUERY }: DrawerA11yOptions = {},
) {
  useEffect(() => {
    const desktop =
      typeof window.matchMedia === 'function' ? window.matchMedia(desktopQuery) : null;
    const drawer = drawerRef.current;
    const updateVisibility = () => {
      const hidden = !open && !desktop?.matches;
      drawer?.toggleAttribute('inert', hidden);
      if (hidden) drawer?.setAttribute('aria-hidden', 'true');
      else drawer?.removeAttribute('aria-hidden');
    };
    updateVisibility();
    const onBreakpoint = (e: MediaQueryListEvent) => {
      updateVisibility();
      if (e.matches && open) onClose();
    };
    desktop?.addEventListener('change', onBreakpoint);
    const unsubscribe = () => desktop?.removeEventListener('change', onBreakpoint);
    if (!open) return unsubscribe;
    if (desktop?.matches) {
      onClose();
      return unsubscribe;
    }
    const opener = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    const previousPriority = document.body.style.getPropertyPriority('overflow');
    document.body.style.setProperty('overflow', 'hidden', previousPriority);
    const items = () =>
      drawer ? Array.from(drawer.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(isFocusable) : [];
    items()[0]?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // A nested menu (user dropdown) owns its own Escape.
        if (e.defaultPrevented || (e.target as HTMLElement | null)?.closest?.('[role="menu"]')) {
          return;
        }
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== 'Tab' || !drawer) return;
      const list = items();
      if (list.length === 0) return;
      const first = list[0];
      const last = list[list.length - 1];
      const active = document.activeElement;
      if (!drawer.contains(active)) {
        // Focus escaped (e.g. clicked the backdrop): pull it back in.
        e.preventDefault();
        first.focus();
      } else if (e.shiftKey && active === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      unsubscribe();
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.setProperty('overflow', previousOverflow, previousPriority);
      if (opener?.isConnected) opener.focus();
    };
  }, [open, onClose, drawerRef, desktopQuery]);
}
