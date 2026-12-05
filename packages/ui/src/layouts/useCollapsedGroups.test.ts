import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it } from 'vitest';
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
