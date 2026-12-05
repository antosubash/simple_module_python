import { describe, expect, test } from 'vitest';
import type { MenuItem } from '../types';
import { findActiveItem, flattenMenu } from './menu';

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
