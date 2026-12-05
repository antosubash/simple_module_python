import { act, renderHook } from '@testing-library/react';
import { StrictMode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useCollapsedGroups } from './useCollapsedGroups';

beforeEach(() => localStorage.clear());

it('composes toggles of different groups in one tick and persists both', () => {
  const { result } = renderHook(() => useCollapsedGroups('sidebar'));
  act(() => {
    result.current.toggle('access');
    result.current.toggle('content');
  });
  expect(result.current.isCollapsed('access')).toBe(true);
  expect(result.current.isCollapsed('content')).toBe(true);
  expect(JSON.parse(localStorage.getItem('sm.nav.collapsed.sidebar') ?? 'null')).toEqual([
    'access',
    'content',
  ]);
});

it('cancels two toggles of the same group in one tick', () => {
  const { result } = renderHook(() => useCollapsedGroups('sidebar'));
  act(() => {
    result.current.toggle('access');
    result.current.toggle('access');
  });
  expect(result.current.isCollapsed('access')).toBe(false);
  expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('[]');
});

it('keeps strings in a stored array while dropping non-strings', () => {
  localStorage.setItem('sm.nav.collapsed.sidebar', '[1,"access",null,{},false,"content"]');
  const { result } = renderHook(() => useCollapsedGroups('sidebar'));
  expect(result.current.isCollapsed('access')).toBe(true);
  expect(result.current.isCollapsed('content')).toBe(true);
  act(() => result.current.toggle('access'));
  expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('["content"]');
});

it('never writes from inside the state updater, only the committed state', () => {
  const setItem = vi.spyOn(Storage.prototype, 'setItem');
  const { result } = renderHook(() => useCollapsedGroups('sidebar'), { wrapper: StrictMode });
  expect(setItem).not.toHaveBeenCalled();
  act(() => result.current.toggle('access'));
  expect(result.current.isCollapsed('access')).toBe(true);
  expect(setItem.mock.calls.every(([, value]) => value === '["access"]')).toBe(true);
  expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('["access"]');
  setItem.mockRestore();
});

it('does not rewrite stored state on mount', () => {
  localStorage.setItem('sm.nav.collapsed.sidebar', '[1,"access"]');
  renderHook(() => useCollapsedGroups('sidebar'));
  expect(localStorage.getItem('sm.nav.collapsed.sidebar')).toBe('[1,"access"]');
});
