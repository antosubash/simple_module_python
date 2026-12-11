import { describe, expect, test } from 'vitest';
import type { MenuItem } from '../types';
import { findActiveItem, flattenMenu, formatBadgeCount, resolveMenuBadgeCount } from './menu';

const child: MenuItem = { label: 'Segments', url: '/admin/newsletter/segments', icon: 'users' };
const parent: MenuItem = {
  label: 'Campaigns',
  url: '/admin/newsletter/',
  icon: 'mail',
  children: [child],
};

describe('menu traversal', () => {
  test('flattens parents and children in display order, retaining the original items', () => {
    const home = { label: 'Home', url: '/', icon: 'home' };
    expect(flattenMenu([home, parent])).toEqual([home, parent, child]);
    expect(flattenMenu([parent])[1]).toBe(child);
    expect(flattenMenu([])).toEqual([]);
  });

  test.each([
    ['/admin/newsletter/segments/3', 'Segments'],
    ['https://example.test/admin/newsletter/segments/3?q=a#edit', 'Segments'],
    ['/admin/newsletter/?page=2', 'Campaigns'],
    ['/admin/newsletter-archive', null],
    ['/unrelated', null],
  ])('picks the longest matching path for %s', (url, label) => {
    expect(findActiveItem([parent], url)?.label ?? null).toBe(label);
  });

  test('compares normalized paths rather than raw URL lengths', () => {
    const longQuery = { label: 'Parent', url: '/admin/newsletter/?long=query', icon: '' };
    expect(findActiveItem([longQuery, child], '/admin/newsletter/segments/3')).toBe(child);
    expect(findActiveItem([], '/')).toBeNull();
  });
});

test('selects a visible child when its restricted parent uses that child URL', () => {
  const container = { ...parent, url: '/admin/newsletter/segments/' };
  expect(findActiveItem([container], '/admin/newsletter/segments/3')).toBe(child);
});

describe('menu badge helpers', () => {
  const props = {
    unreadCount: 7,
    notifications: { unreadCount: 12, nested: { count: 150 }, zero: 0, negative: -3 },
    bad: {
      float: 2.5,
      text: '4',
      flag: true,
      list: [1],
      nan: Number.NaN,
      inf: Infinity,
      nil: null,
    },
  };

  test('resolves positive integers for flat and dotted paths', () => {
    expect(resolveMenuBadgeCount(props, 'unreadCount')).toBe(7);
    expect(resolveMenuBadgeCount(props, 'notifications.unreadCount')).toBe(12);
    expect(resolveMenuBadgeCount(props, 'notifications.nested.count')).toBe(150);
  });

  test.each([
    undefined,
    '',
    'missing',
    'notifications.missing',
    'notifications.zero',
    'notifications.negative',
    'bad.float',
    'bad.text',
    'bad.flag',
    'bad.list.0',
    'bad.nan',
    'bad.inf',
    'bad.nil.child',
    'unreadCount.child',
    'notifications..unreadCount',
    '.unreadCount',
    'toString',
    'notifications.constructor',
  ])('returns null for %s', (path) => {
    expect(resolveMenuBadgeCount(props, path)).toBeNull();
  });

  test('formats counts and caps above 99 at 99+', () => {
    expect(formatBadgeCount(1)).toBe('1');
    expect(formatBadgeCount(99)).toBe('99');
    expect(formatBadgeCount(100)).toBe('99+');
    expect(formatBadgeCount(420)).toBe('99+');
  });
});
