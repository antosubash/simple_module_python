import { Link } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { Slot, slots } from '../extensions';
import { useIsDesktop } from '../layouts/useDrawerA11y';
import { isUnder, samePath, trimmed } from '../lib/current-path';
import { findActiveItem, flattenMenu } from '../lib/menu';
import { isPostMenuItem, type MenuItem } from '../types';
import { CommandPalette } from './CommandPalette';
import { LocaleSwitcher } from './LocaleSwitcher';
import { usePageHeading } from './page-heading';
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from './ui/breadcrumb';

interface AppTopbarProps {
  navItems: MenuItem[];
  accountItems: MenuItem[];
  currentUrl: string;
  /**
   * Pre-resolved active section — the sidebar needs the same answer to
   * highlight its own entry, so it resolves it once (via `findActiveItem` /
   * `findSection` below) and passes the result down instead of AppTopbar
   * walking `navItems` a second time for the same render.
   */
  activeMenuItem: MenuItem | null;
}

/** Public navigation still renders only top-level entries. */
export function activeSection(items: MenuItem[], url: string): MenuItem | null {
  let best: MenuItem | null = null;
  for (const item of items) {
    if (!isUnder(url, item.url)) continue;
    // Compare normalized paths so a trailing slash cannot outweigh a path segment.
    if (!best || trimmed(item.url).length > trimmed(best.url).length) best = item;
  }
  return best;
}

/** Resolve a declared section url against the menu the viewer can actually see. */
export function findSection(items: MenuItem[], sectionUrl: string | null): MenuItem | null {
  if (!sectionUrl) return null;
  const item = findActiveItem(items, sectionUrl);
  return item && samePath(item.url, sectionUrl) ? item : null;
}

/**
 * The bar above every app screen: where you are, and how to get anywhere else.
 *
 * Desktop only. Below `lg` the sidebar collapses behind a hamburger and the
 * mobile bar already carries the brand and the locale control; stacking a
 * second 56px strip under it would spend a tenth of a phone screen restating
 * the heading that is about to be rendered directly beneath it.
 */
export function AppTopbar({ navItems, accountItems, currentUrl, activeMenuItem }: AppTopbarProps) {
  const { t } = useT();
  const isDesktop = useIsDesktop();
  const heading = usePageHeading(currentUrl);
  // Signing out was reachable only from the avatar dropdown and ⌘K. The item
  // itself stays registry-owned: every auth provider registers exactly one
  // USER_DROPDOWN entry with `icon="log-out"` and `method="post"` (users,
  // keycloak). Matching the icon first means a second POST account action —
  // which the invariant does not forbid — cannot be mislabelled "Log out".
  const postItems = flattenMenu(accountItems).filter(isPostMenuItem);
  const logout = postItems.find((entry) => entry.icon === 'log-out') ?? postItems[0];
  const section = activeMenuItem;
  // Only a genuine sub-page earns a second crumb — on a section's own index the
  // heading and the section name are the same word, and "Users / Users" is noise.
  // This is a naming convention, not a guarantee: a sub-page whose title equals
  // its section's menu label would collapse to one crumb too. Title your
  // sub-pages more specifically than their section.
  const leaf = heading && heading !== section?.label ? heading : null;

  return (
    <header className="sticky top-0 z-20 hidden h-[var(--app-chrome-h)] shrink-0 items-center justify-between gap-4 border-b border-border bg-card px-7 lg:flex">
      <Breadcrumb aria-label={t(keys.ui.nav.breadcrumb)}>
        <BreadcrumbList className="text-[13px]">
          {section ? (
            <>
              <BreadcrumbItem>
                {leaf ? (
                  <BreadcrumbLink asChild>
                    <Link
                      href={section.url}
                      className="inline-flex items-center pointer-coarse:min-h-11"
                    >
                      {section.label}
                    </Link>
                  </BreadcrumbLink>
                ) : (
                  <BreadcrumbPage>{section.label}</BreadcrumbPage>
                )}
              </BreadcrumbItem>
              {leaf && (
                <>
                  <BreadcrumbSeparator />
                  <BreadcrumbItem>
                    <BreadcrumbPage>{leaf}</BreadcrumbPage>
                  </BreadcrumbItem>
                </>
              )}
            </>
          ) : (
            heading && (
              <BreadcrumbItem>
                <BreadcrumbPage>{heading}</BreadcrumbPage>
              </BreadcrumbItem>
            )
          )}
        </BreadcrumbList>
      </Breadcrumb>

      <div className="flex items-center gap-3">
        <CommandPalette navItems={navItems} accountItems={accountItems} />
        {isDesktop !== false && <Slot name={slots.topbarActions} props={{ surface: 'desktop' }} />}
        <LocaleSwitcher />
        {logout && (
          <Link
            href={logout.url}
            method="post"
            as="button"
            className="inline-flex items-center rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 pointer-coarse:min-h-11"
          >
            {t(keys.ui.topbar.log_out)}
          </Link>
        )}
      </div>
    </header>
  );
}
