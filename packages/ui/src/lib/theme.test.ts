import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  applyTheme,
  initTheme,
  readThemePreference,
  resolveTheme,
  setThemePreference,
  THEME_STORAGE_KEY,
} from './theme';

function stubMatchMedia(prefersDark: boolean, legacy = false) {
  const listeners = new Set<(e: MediaQueryListEvent) => void>();
  const mql = legacy
    ? {
        matches: prefersDark,
        addListener: (fn: (e: MediaQueryListEvent) => void) => listeners.add(fn),
        removeListener: (fn: (e: MediaQueryListEvent) => void) => listeners.delete(fn),
      }
    : {
        matches: prefersDark,
        addEventListener: (_: string, fn: (e: MediaQueryListEvent) => void) => listeners.add(fn),
        removeEventListener: (_: string, fn: (e: MediaQueryListEvent) => void) =>
          listeners.delete(fn),
      };
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => mql),
  );
  return { listeners, mql };
}

beforeEach(() => {
  localStorage.clear();
  document.documentElement.classList.remove('dark');
  vi.unstubAllGlobals();
});

describe('theme', () => {
  it('resolves, reads, applies, and persists theme preferences', () => {
    expect([
      resolveTheme('system', true),
      resolveTheme('system', false),
      resolveTheme('light', true),
      resolveTheme('dark', false),
    ]).toEqual(['dark', 'light', 'light', 'dark']);
    expect(readThemePreference()).toBe('system');
    localStorage.setItem(THEME_STORAGE_KEY, 'neon');
    expect(readThemePreference()).toBe('system');
    stubMatchMedia(true);
    applyTheme('system');
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    setThemePreference('light');
    expect([
      localStorage.getItem(THEME_STORAGE_KEY),
      document.documentElement.classList.contains('dark'),
    ]).toEqual(['light', false]);
  });

  it('initTheme follows OS in system mode, supports legacy addListener, and handles missing listeners', () => {
    const { listeners, mql } = stubMatchMedia(false);
    const stop = initTheme();
    mql.matches = true;
    for (const fn of listeners) fn({ matches: true } as MediaQueryListEvent);
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    stop();
    expect(listeners.size).toBe(0);

    localStorage.setItem(THEME_STORAGE_KEY, 'light');
    const exp = stubMatchMedia(false);
    const stopExp = initTheme();
    for (const fn of exp.listeners) fn({ matches: true } as MediaQueryListEvent);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    stopExp();

    localStorage.clear();
    const leg = stubMatchMedia(false, true);
    const stopLeg = initTheme();
    leg.mql.matches = true;
    for (const fn of leg.listeners) fn({ matches: true } as MediaQueryListEvent);
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    stopLeg();
    expect(leg.listeners.size).toBe(0);

    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: false })),
    );
    localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    expect(() => initTheme()()).not.toThrow();
  });
});
