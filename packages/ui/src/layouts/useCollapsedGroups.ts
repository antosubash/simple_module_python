import { useState } from 'react';

function readCollapsed(section: string): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(`sm.nav.collapsed.${section}`) ?? '[]');
    return Array.isArray(value) && value.every((key) => typeof key === 'string') ? value : [];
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
      const next = state.keys.includes(key)
        ? state.keys.filter((entry) => entry !== key)
        : [...state.keys, key];
      setState({ section, keys: next });
      try {
        localStorage.setItem(`sm.nav.collapsed.${section}`, JSON.stringify(next));
      } catch {
        // Navigation must still work when browser storage is unavailable or full.
      }
    },
  };
}
