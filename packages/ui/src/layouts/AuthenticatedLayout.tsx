import type React from 'react';
import { useLayoutComponents } from './LayoutComponentsProvider';
import { DEFAULT_SIDEBAR_THEME, SidebarLayout } from './SidebarLayout';

const THEME = {
  ...DEFAULT_SIDEBAR_THEME,
  mobileTitleLabel: 'App',
} as const;

export function AuthenticatedLayout({ children }: { children: React.ReactNode }) {
  return (
    // Locale lives in the topbar beside search (and in the drawer footer on
    // phones) — the sidebar header slot put a language control directly under
    // the wordmark, where it read as part of the branding rather than a setting.
    <SidebarLayout menuKey="sidebar" theme={THEME}>
      {children}
    </SidebarLayout>
  );
}

/** Resolves the host-registered ``AppLayout`` override or falls back to ``AuthenticatedLayout``. */
export function AppShellLayout({ children }: { children: React.ReactNode }) {
  const { AppLayout } = useLayoutComponents();
  const Shell = AppLayout ?? AuthenticatedLayout;
  return <Shell>{children}</Shell>;
}
