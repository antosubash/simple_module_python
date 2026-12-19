import { Link } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { ChevronLeft, Menu } from 'lucide-react';
import type React from 'react';
import { useEffect, useState } from 'react';
import { type PageMobileAction, usePageChrome } from '../components/page-heading';
import { Button } from '../components/ui/button';
import { Slot, slots } from '../extensions';
import { initials } from '../lib/initials';
import type { SidebarTheme } from './sidebar-theme';
import { SIDEBAR_ICON_FOCUS } from './sidebar-theme';
import { useIsDesktop } from './useDrawerA11y';

interface MobileBarProps {
  theme: SidebarTheme;
  /** Shown while no page has reported a title yet. */
  appName: string;
  currentUrl: string;
  user?: { name: string; email: string } | null;
  onOpen: () => void;
  sidebarOpen: boolean;
  sidebarId: string;
  keepMenuTrigger?: boolean;
}

// 44px is the phone hit-target floor; the bar itself is 56px, so the controls
// have room to meet it without the row growing.
const TAP = 'min-h-11 min-w-11';

// MobileBar always paints on the near-black sidebar surface (`bg-app-sidebar`),
// even in light mode. Scope the semantic surface tokens on the right-hand slot
// container so `topbar.actions` contributions (ghost/outline/secondary/link/
// primary Buttons, links, icons, inputs) keep light-on-dark contrast without
// leaking into portaled popovers or losing custom brand hues.
export const MOBILE_BAR_ACTIONS_SURFACE = [
  'text-app-sidebar-text',
  '[--background:var(--color-app-sidebar)]',
  '[--foreground:var(--color-app-sidebar-text)]',
  '[--primary:var(--color-primary-400)]',
  '[--primary-foreground:var(--color-app-sidebar)]',
  '[--secondary:var(--color-app-sidebar-hover)]',
  '[--secondary-foreground:var(--color-app-sidebar-text)]',
  '[--muted:var(--color-app-sidebar-hover)]',
  '[--muted-foreground:var(--color-app-sidebar-text-muted)]',
  '[--accent:var(--color-app-sidebar-hover)]',
  '[--accent-foreground:var(--color-app-sidebar-text)]',
  '[--border:var(--color-dark-border)]',
  '[--color-border:var(--color-dark-border)]',
  '[--input:var(--color-dark-border-hover)]',
  '[--ring:var(--color-app-sidebar-text)]',
  '[--color-primary-text:var(--color-primary-300)]',
  '[--color-primary-text-hover:var(--color-primary-200)]',
].join(' ');

function ActionSlot({ action }: { action: PageMobileAction }) {
  const className = `${TAP} inline-flex items-center justify-center rounded-lg px-2 text-[13.5px] font-medium text-primary-300 transition-colors hover:text-white ${SIDEBAR_ICON_FOCUS}`;
  if (action.href) {
    return (
      <Link href={action.href} className={className}>
        {action.label}
      </Link>
    );
  }
  return (
    <button type="button" onClick={action.onClick} className={className}>
      {action.label}
    </button>
  );
}

/**
 * The bar above every app screen on a phone.
 *
 * Split out of `SidebarLayout` to keep that file within the repo's 300-line
 * cap. It carries what the deck's phone frames carry: a way back (the drawer
 * and/or the page's own parent), the page's name, compact `topbar.actions`
 * extension controls (when the mobile surface is active and the page declares
 * no `mobileAction`), and the one action that page considers primary. The brand
 * lives in the drawer header — repeating
 * it here spent the only line of text on the screen restating what the user
 * already knows they are inside of.
 */
export function MobileBar({
  theme,
  appName,
  currentUrl,
  user,
  onOpen,
  sidebarOpen,
  sidebarId,
  keepMenuTrigger = false,
}: MobileBarProps): React.ReactElement {
  const { t } = useT();
  const isDesktop = useIsDesktop();
  const chrome = usePageChrome(currentUrl);
  const action = chrome?.mobileAction;
  const [settled, setSettled] = useState<{ url: string; hadAction: boolean } | null>(null);
  const showTopbarActions =
    !action &&
    isDesktop === false &&
    (settled?.url === currentUrl || chrome !== null || settled?.hadAction === false);
  useEffect(() => {
    setSettled({ url: currentUrl, hadAction: Boolean(action) });
  }, [currentUrl, action]);

  return (
    <div
      className={`sticky top-0 z-40 flex h-[var(--app-chrome-h)] items-center gap-3 ${theme.sidebarBg} px-4 lg:hidden`}
    >
      {chrome?.back && (
        <Link
          href={chrome.back}
          aria-label={t(keys.ui.sidebar.back)}
          className={`${TAP} shrink-0 -ml-2 inline-flex items-center justify-center rounded-md text-sidebar-icon transition-colors hover:bg-white/10 hover:text-white ${SIDEBAR_ICON_FOCUS}`}
        >
          <ChevronLeft aria-hidden="true" className="h-6 w-6" strokeWidth={1.8} />
        </Link>
      )}
      {(!chrome?.back || keepMenuTrigger) && (
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onOpen}
          aria-expanded={sidebarOpen}
          aria-controls={sidebarId}
          aria-label={t(keys.ui.sidebar.open)}
          className={`${TAP} shrink-0 -ml-2 text-sidebar-icon hover:bg-white/10 hover:text-white ${SIDEBAR_ICON_FOCUS}`}
        >
          <Menu aria-hidden="true" className="h-6 w-6" strokeWidth={1.8} />
        </Button>
      )}

      <span
        className={
          chrome?.mono
            ? 'truncate font-mono text-sm text-white'
            : 'truncate font-display text-[15px] font-bold text-white'
        }
      >
        {chrome?.title ?? appName}
      </span>

      <div className={`ml-auto flex shrink-0 items-center gap-2 ${MOBILE_BAR_ACTIONS_SURFACE}`}>
        {showTopbarActions && <Slot name={slots.topbarActions} props={{ surface: 'mobile' }} />}
        {action ? (
          <ActionSlot action={action} />
        ) : (
          user && (
            <span
              aria-hidden="true"
              className="flex h-8 w-8 items-center justify-center rounded-full bg-white/10 text-xs font-bold text-white"
            >
              {initials(user.name, user.email)}
            </span>
          )
        )}
      </div>
    </div>
  );
}
