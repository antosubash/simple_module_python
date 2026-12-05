/**
 * Localization primitives — thin wrapper over i18next + react-i18next.
 *
 * Exports the surface the rest of the host consumes:
 *  - configureI18n: call once at boot with the active-locale messages
 *  - updateI18n: call when an Inertia visit brings a new locale
 *  - useT: React hook for translation
 *  - t: non-hook accessor (for use in schemas or utilities)
 */

import i18next from 'i18next';
import { initReactI18next } from 'react-i18next';
// Side-effect import: activates `i18next` module augmentation so every
// consumer of this package gets typed `t()` automatically.
import './types';
import { keys as frameworkKeys } from './keys.generated';

/** Extended by generated module keys and the app-owned catalog. */
// biome-ignore lint/suspicious/noEmptyInterface: consumers augment this interface.
export interface TranslationResources {}

/** Compatibility key tree extended by the app aggregate. */
// biome-ignore lint/suspicious/noEmptyInterface: consumers augment this interface.
export interface TranslationKeys {}

export const keys = { ...frameworkKeys } as typeof frameworkKeys & TranslationKeys;

/** Called by the app-owned aggregate before lazy module pages execute. */
export function registerTranslationKeys(catalog: object): void {
  Object.assign(keys, catalog);
}

type Messages = Record<string, string>;

interface ConfigureOptions {
  locale: string;
  messages: Messages;
}

let configured = false;

/** Path of the server-rendered page whose `<html lang>` the server declared. */
let serverLangPath: string | undefined;

function pathOf(url: string | undefined): string | undefined {
  if (url !== undefined) return new URL(url, 'http://localhost').pathname;
  return typeof location === 'undefined' ? undefined : location.pathname;
}

/**
 * Keep `<html lang>` in step with the active locale unless the server owns it.
 *
 * A page whose content has its own language renders `<html lang="<page
 * language>" data-shell-lang>`; client code reads `lang` to fetch content in
 * that language (#1381). The marker belongs to the document the server
 * rendered: Inertia keeps the `<html>` element across visits, so once a visit
 * lands on another path the marker is dropped and `lang` follows the locale.
 */
function syncDocumentLang(locale: string, url?: string): void {
  if (typeof document === 'undefined' || !document.documentElement || !locale) return;
  const html = document.documentElement;
  if (html.hasAttribute?.('data-shell-lang')) {
    const path = pathOf(url);
    serverLangPath ??= path;
    if (path === serverLangPath) return;
    html.removeAttribute('data-shell-lang');
    serverLangPath = undefined;
  }
  html.lang = locale;
}

/**
 * Re-sync `<html lang>` after an Inertia visit to `url`. Called by
 * `subscribeI18nToNavigation` on every successful visit.
 *
 * @internal
 */
export function syncDocumentLangAfterVisit(url: string): void {
  syncDocumentLang(i18next.language, url);
}

export function configureI18n(opts: ConfigureOptions): void {
  if (configured) {
    updateI18n(opts);
    return;
  }
  syncDocumentLang(opts.locale);
  i18next.use(initReactI18next).init({
    lng: opts.locale,
    fallbackLng: opts.locale,
    resources: {
      [opts.locale]: { translation: opts.messages },
    },
    // Our keys are flat strings-with-dots (e.g. "products.browse.title"),
    // not nested objects. Disable separator processing so i18next looks
    // up the entire key verbatim rather than trying to traverse by dots.
    keySeparator: false,
    nsSeparator: false,
    interpolation: {
      escapeValue: false, // React already escapes
      prefix: '{',
      suffix: '}',
    },
    returnNull: false,
    react: {
      // Re-render when a catalog is added after boot. react-i18next binds to
      // `languageChanged` by default and to *no* store events, so an
      // `addResourceBundle` landed silently: components that had already
      // rendered kept showing raw keys.
      //
      // That is the normal path here, not an edge case. Signing in swaps the
      // anonymous catalog for one including admin-only modules at the same
      // locale, so every admin screen rendered "dashboard.home.title" until
      // the user happened to hard-refresh.
      bindI18nStore: 'added',
    },
  });
  configured = true;
}

export function updateI18n(opts: ConfigureOptions): void {
  i18next.addResourceBundle(
    opts.locale,
    'translation',
    opts.messages,
    /* deep */ true,
    /* overwrite */ true,
  );
  if (i18next.language !== opts.locale) {
    i18next.changeLanguage(opts.locale);
  }
  syncDocumentLang(opts.locale);
}

/**
 * The active UI language, for `Intl` / `toLocale*String` calls. Passing
 * `undefined` there follows the browser's locale, which shows US dates on a
 * German page when the browser is en-US.
 */
export function activeLocale(): string | undefined {
  return i18next.language || undefined;
}

/** Any key of the merged catalogs — the type `t()` accepts for a key held in a variable. */
export type { ParseKeys as TranslationKey } from 'i18next';
export { t } from 'i18next';
export { useTranslation as useT } from 'react-i18next';
