import { router, usePage } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import type React from 'react';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { findSection } from '../components/AppTopbar';
import { BrandingBanner } from '../components/BrandingBanner';
import { BrandingFooter } from '../components/BrandingFooter';
import { BrandingHead } from '../components/BrandingHead';
import { DemoBanner } from '../components/DemoBanner';
import { LocaleSwitcher, useHasMultipleLocales } from '../components/LocaleSwitcher';
import { PageHeadingProvider, usePageSection } from '../components/page-heading';
import { Toaster } from '../components/ui/sonner';
import { TooltipProvider } from '../components/ui/tooltip';
import { darkSurfaceLogo } from '../lib/brand';
import { useHomeUrl } from '../lib/home-url';
import { findActiveItem } from '../lib/menu';
import type { MenuItem } from '../types';
import { useLayoutComponents } from './LayoutComponentsProvider';
import { MobileBar } from './MobileBar';
import { SidebarBrandRow } from './SidebarBrandRow';
import { SidebarNav } from './SidebarNav';
import { DEFAULT_SIDEBAR_THEME, type SidebarTheme } from './sidebar-theme';
import { useDrawerA11y } from './useDrawerA11y';

// A stable reference for "no items" — `menus?.[key] ?? []` would otherwise
// mint a fresh empty array every render, and that array flows into
// CommandPalette's `useMemo([navItems, accountItems])`, defeating it on every
// render where a menu is absent instead of only when its contents change.
const NO_ITEMS: MenuItem[] = [];

interface SidebarLayoutProps {
  children: React.ReactNode;
  menuKey: 'sidebar' | 'adminSidebar';
  theme: SidebarTheme;
  headerSlot?: React.ReactNode;
  footerNavSlot?: React.ReactNode;
}

/**
 * Thin wrapper so the shell itself sits *inside* the heading provider — the
 * sidebar reads the section a page declares, which it cannot do from the same
 * component that renders the provider.
 */
export function SidebarLayout(props: SidebarLayoutProps) {
  return (
    <PageHeadingProvider>
      <SidebarShell {...props} />
    </PageHeadingProvider>
  );
}

function SidebarShell({ children, menuKey, theme, headerSlot, footerNavSlot }: SidebarLayoutProps) {
  const { UserMenu, Topbar } = useLayoutComponents();
  const { t } = useT();
  const page = usePage();
  const { auth, menus, menuGroups, branding } = page.props;
  const homeUrl = useHomeUrl();
  const currentUrl = page.url;
  const appName = branding?.appName || theme.mobileTitleLabel;
  const logoUrl = branding?.logoUrl ?? null;
  const footerLinks = branding?.footerLinks;
  // The sidebar and mobile bar are near-black whatever the theme, so they take
  // the dark logo variant when one exists. The layout footer follows the theme,
  // so it keeps the primary logo.
  const darkLogoUrl = darkSurfaceLogo(branding);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const closeSidebar = useCallback(() => setSidebarOpen(false), []);
  const drawerRef = useRef<HTMLElement>(null);
  const drawerId = useId();
  useEffect(() => {
    const stopNavigate = router.on('navigate', ({ detail: { type } }) => {
      // Server visits are handled below; partial reloads can emit navigate too.
      if (type === 'history') closeSidebar();
    });
    const stopClientVisit = router.on('clientVisit', ({ detail: { replace } }) => {
      if (!replace) closeSidebar();
    });
    const stopBefore = router.on('before', (event) => {
      const { visit } = event.detail;
      if (visit.prefetch || visit.only.length || visit.except.length || visit.reset.length) return;
      // Same-URL and replacement visits emit no navigate event, even from cache.
      // Wait for every leave guard to have a chance to cancel the visit.
      queueMicrotask(() => {
        if (!event.defaultPrevented) closeSidebar();
      });
    });
    return () => {
      stopNavigate();
      stopClientVisit();
      stopBefore();
    };
  }, [closeSidebar]);
  useDrawerA11y(sidebarOpen, closeSidebar, drawerRef);

  const menuItems = menus?.[menuKey] ?? NO_ITEMS;
  // ⌘K reaches everything the viewer can open, not just the shell they are
  // standing in. Both sidebars are already filtered by roles and permissions,
  // so this widens reach without offering anything they cannot use — whereas
  // indexing only `menuKey` made every admin screen unreachable from the app
  // shell the moment they moved to their own sidebar.
  // Keyed by url so a module that somehow contributes the same destination to
  // both sections is listed once. MenuRegistry buckets each item into exactly
  // one section, so this is a cheap invariant guard rather than a live case.
  const paletteItems = useMemo(
    () =>
      Array.from(
        new Map(
          [...(menus?.sidebar ?? NO_ITEMS), ...(menus?.adminSidebar ?? NO_ITEMS)].map(
            (item) => [item.url, item] as const,
          ),
        ).values(),
      ),
    [menus?.sidebar, menus?.adminSidebar],
  );
  const declaredSection = usePageSection(currentUrl);
  const hasLocaleChoice = useHasMultipleLocales();
  // Same "which entry does this page belong to" resolution AppTopbar uses for
  // the breadcrumb, so the sidebar highlight and the breadcrumb never disagree.
  const active = findActiveItem(menuItems, currentUrl) ?? findSection(menuItems, declaredSection);

  return (
    <TooltipProvider>
      <BrandingHead />
      <BrandingBanner />
      <DemoBanner />
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[100] focus:rounded-md focus:bg-background focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-foreground focus:shadow-lg focus:ring-2 focus:ring-ring focus:outline-none"
      >
        {t(keys.ui.sidebar.skip_to_content)}
      </a>
      {/* --app-chrome-h names the height of the bar above the content — the
          topbar on lg, the mobile bar below it, both mutually exclusive.
          Both bars size themselves off this one variable (h-[var(--app-chrome-h)])
          instead of a hardcoded `h-14`, so they cannot drift out of sync with
          each other or with pages that subtract it to fill the viewport. */}
      <div className="min-h-screen bg-background [--app-chrome-h:3.5rem]">
        <MobileBar
          theme={theme}
          appName={appName}
          currentUrl={currentUrl}
          user={auth?.user}
          onOpen={() => setSidebarOpen(true)}
          sidebarOpen={sidebarOpen}
          sidebarId={drawerId}
          keepMenuTrigger={menuKey === 'adminSidebar'}
        />

        {/* Mobile overlay */}
        {sidebarOpen && (
          <button
            type="button"
            // Out of the tab order deliberately: this backdrop is the
            // click-outside affordance, and as a full-screen control it can
            // show no meaningful focus ring. Keyboard users close the sidebar
            // with the X button beside the logo, which is focusable and does
            // carry a visible ring — so this is one less invisible tab stop,
            // not a lost route out.
            tabIndex={-1}
            aria-label={t(keys.ui.sidebar.close)}
            className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm lg:hidden cursor-default"
            onClick={closeSidebar}
          />
        )}

        {/* Sidebar */}
        <aside
          ref={drawerRef}
          id={drawerId}
          // Only a dialog while the phone drawer is open; otherwise it is the
          // plain desktop sidebar.
          {...(sidebarOpen
            ? { role: 'dialog', 'aria-modal': true, 'aria-label': t(keys.ui.sidebar.drawer) }
            : {})}
          className={`fixed inset-y-0 left-0 z-50 ${menuKey === 'adminSidebar' ? 'w-[85vw] max-w-80' : 'w-full'} sm:w-72 lg:w-64 ${theme.sidebarBg} flex flex-col border-r border-white/[0.06] transition-transform duration-200 ease-in-out lg:translate-x-0 lg:z-30 ${sidebarOpen ? 'translate-x-0' : '-translate-x-full'}`}
        >
          <SidebarBrandRow
            theme={theme}
            appName={appName}
            logoUrl={darkLogoUrl}
            homeUrl={homeUrl}
            onClose={closeSidebar}
            compactOnLandscape={menuKey === 'adminSidebar'}
          />

          {headerSlot}

          <SidebarNav
            menuItems={menuItems}
            groups={menuGroups?.[menuKey]}
            section={menuKey}
            adminItems={menus?.adminSidebar ?? NO_ITEMS}
            active={active}
            theme={theme}
            showAdminLink={menuKey === 'sidebar'}
            onNavigate={closeSidebar}
          />

          {/* Reserve space below the scroll area so account chrome cannot cover navigation. */}
          <div className="shrink-0">
            {footerNavSlot && <div className="px-3 pb-3">{footerNavSlot}</div>}

            {/* The topbar carries the locale on desktop; on a phone it belongs
              here rather than in the bar, where the deck puts the page title
              and the page's own action. A single-locale install gets nothing:
              the topbar's inert pill exists to balance a row of controls, and
              there is no such row here. */}
            {hasLocaleChoice && (
              <div className="border-t border-white/[0.06] px-3 py-2 lg:hidden">
                <LocaleSwitcher className="w-full min-h-11 border-white/15 text-app-sidebar-text hover:bg-white/10 hover:text-white" />
              </div>
            )}

            {/* User section — avatar row opens a dropdown with Profile / Logout / etc. */}
            {auth?.user && (
              <UserMenu
                user={auth.user}
                items={menus?.userDropdown ?? NO_ITEMS}
                hoverBg={theme.hoverBg}
                mutedTextClass={theme.mutedTextClass}
                onNavigate={closeSidebar}
              />
            )}
          </div>
        </aside>

        {/* Main content */}
        <main className="flex min-h-screen min-w-0 flex-col lg:ml-64">
          <Topbar
            navItems={paletteItems}
            accountItems={menus?.userDropdown ?? NO_ITEMS}
            currentUrl={currentUrl}
            activeMenuItem={active}
          />
          <div id="main" tabIndex={-1} className="min-w-0 flex-1 outline-none">
            {children}
          </div>
          <BrandingFooter
            appName={appName}
            logoUrl={logoUrl}
            links={footerLinks}
            footerText={branding?.footerText}
            variant="app"
          />
        </main>
      </div>
      {/* Mounted here, not in a concrete layout, so every sidebar shell (app and admin) can toast. */}
      <Toaster richColors position="bottom-right" />
    </TooltipProvider>
  );
}

export type { SidebarTheme };
export { DEFAULT_SIDEBAR_THEME };
