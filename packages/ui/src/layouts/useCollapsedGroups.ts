import { useEffect, useState } from 'react';

function readCollapsed(section: string): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(`sm.nav.collapsed.${section}`) ?? '[]');
    return Array.isArray(value) ? value.filter((key) => typeof key === 'string') : [];
  } catch {
    return [];
  }
}

interface CollapsedState {
  section: string;
  keys: string[];
  /** Set by a user toggle; a freshly read state is never written back. */
  dirty: boolean;
}

export function useCollapsedGroups(section: string): {
  isCollapsed(key: string): boolean;
  toggle(key: string): void;
} {
  const [state, setState] = useState<CollapsedState>(() => ({
    section,
    keys: readCollapsed(section),
    dirty: false,
  }));
  if (state.section !== section) setState({ section, keys: readCollapsed(section), dirty: false });

  // Persist committed state only: the updater below must stay pure, because
  // StrictMode and concurrent rendering may run it for a state that never commits.
  useEffect(() => {
    if (!state.dirty) return;
    try {
      localStorage.setItem(`sm.nav.collapsed.${state.section}`, JSON.stringify(state.keys));
    } catch {
      // Navigation must still work when browser storage is unavailable or full.
    }
  }, [state]);

  return {
    isCollapsed: (key) => state.keys.includes(key),
    toggle(key) {
      setState((previous) => ({
        section: previous.section,
        keys: previous.keys.includes(key)
          ? previous.keys.filter((entry) => entry !== key)
          : [...previous.keys, key],
        dirty: true,
      }));
    },
  };
}
