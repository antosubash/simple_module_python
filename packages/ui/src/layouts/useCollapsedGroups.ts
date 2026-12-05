import { useState } from 'react';

function readCollapsed(section: string): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(`sm.nav.collapsed.${section}`) ?? '[]');
    return Array.isArray(value) ? value.filter((key) => typeof key === 'string') : [];
  } catch {
    return [];
  }
}

export function useCollapsedGroups(section: string): {
  isCollapsed(key: string): boolean;
  toggle(key: string): void;
} {
  const [state, setState] = useState(() => ({ section, keys: readCollapsed(section) }));
  if (state.section !== section) setState({ section, keys: readCollapsed(section) });

  return {
    isCollapsed: (key) => state.keys.includes(key),
    toggle(key) {
      setState((previous) => {
        const next = previous.keys.includes(key)
          ? previous.keys.filter((entry) => entry !== key)
          : [...previous.keys, key];
        try {
          localStorage.setItem(`sm.nav.collapsed.${section}`, JSON.stringify(next));
        } catch {
          // Navigation must still work when browser storage is unavailable or full.
        }
        return { section, keys: next };
      });
    },
  };
}
