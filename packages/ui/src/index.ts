export { ConfirmActionDialog } from './components/ConfirmActionDialog';
export { ErrorBoundary } from './components/ErrorBoundary';
export { ErrorScreen } from './components/ErrorScreen';
export { FilterPills } from './components/FilterPills';
export { InterpolatedText } from './components/InterpolatedText';
export { ModuleTabs } from './components/ModuleTabs';
export { NavIcon } from './components/NavIcon';
export { OfflineBanner } from './components/OfflineBanner';
export { PageShell } from './components/PageShell';
export { PaginationBar } from './components/PaginationBar';
export { PasswordInput } from './components/PasswordInput';
export {
  PasswordStrength,
  type StrengthLevel,
  scorePassword,
} from './components/PasswordStrength';
export { SectionTitle } from './components/SectionTitle';
export { SegmentedControl, type SegmentedOption } from './components/SegmentedControl';
export { StatCard } from './components/StatCard';
export * from './extensions';
export { useApiErrorToast } from './hooks/use-api-error-toast';
export { useOnline } from './hooks/use-online';
export { useRelativeTime } from './hooks/use-relative-time';
export { useLeaveGuard } from './hooks/useLeaveGuard';
export { type PageProps, usePageProps } from './hooks/usePageProps';
export { AdminLayout } from './layouts/AdminLayout';
export { AppLayout } from './layouts/AppLayout';
export { AuthCardShell } from './layouts/AuthCardShell';
export { AuthenticatedLayout } from './layouts/AuthenticatedLayout';
export { AuthSplitAside } from './layouts/AuthSplitAside';
export { LayoutComponentsProvider } from './layouts/LayoutComponentsProvider';
export { PublicLayout } from './layouts/PublicLayout';
export { SidebarLayout } from './layouts/SidebarLayout';
export { useCollapsedGroups } from './layouts/useCollapsedGroups';
export {
  DESKTOP_SIDEBAR_QUERY,
  type DrawerA11yOptions,
  useDrawerA11y,
} from './layouts/useDrawerA11y';
export {
  type ApiFetchInit,
  type ApiOptions,
  type ApiResult,
  apiFetch,
  apiResult,
  createApi,
  currentCsrfToken,
  type FieldErrors,
  NETWORK_FAILURE,
  setCsrfToken,
} from './lib/api';
export { reportClientError } from './lib/client-errors';
export { useHomeUrl } from './lib/home-url';
export { initials } from './lib/initials';
export {
  findActiveItem,
  flattenMenu,
  formatBadgeCount,
  resolveMenuBadgeCount,
} from './lib/menu';
export {
  ageOf,
  isStale,
  RELATIVE_AGE_KEYS,
  RELATIVE_UNTIL_KEYS,
  type RelativeAge,
  relativeAge,
  relativeUntil,
  STALE_AFTER_MS,
} from './lib/relative-time';
export {
  isExcluded,
  readNativePrefixes,
  type SpaLinkExclude,
  shouldInterceptNavigation,
  startSpaLinkInterception,
} from './lib/spa-links';
export {
  applyTheme,
  initTheme,
  readThemePreference,
  resolveTheme,
  setThemePreference,
  THEME_STORAGE_KEY,
  type ThemePreference,
} from './lib/theme';
export { TONE, type Tone } from './lib/tone';
export type { I18nSharedProps, MenuGroupInfo, MenuItem, SharedProps } from './types';
