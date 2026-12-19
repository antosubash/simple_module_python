import { describe, expect, test } from 'vitest';
import type { MenuItem } from '../types';
import { darkSurfaceLogo } from './brand';
import { BASE_PRIMARY_RAMP, contrastRatio, deriveBrandRamp, hexToOklch } from './color';
import { isUnder, samePath, toPath } from './current-path';
import { findActiveItem, flattenMenu, formatBadgeCount, resolveMenuBadgeCount } from './menu';
import { resolveServerHead } from './server-head';

describe('lib-routing-theme', () => {
  test('darkSurfaceLogo, hexToOklch, deriveBrandRamp, and contrastRatio', () => {
    expect([
      darkSurfaceLogo({ logoUrl: '/l', logoDarkUrl: '/d' }),
      darkSurfaceLogo({ logoUrl: '/l', logoDarkUrl: null }),
      darkSurfaceLogo({ logoUrl: null, logoDarkUrl: null }),
      darkSurfaceLogo(null),
    ]).toEqual(['/d', '/l', null, null]);
    expect(hexToOklch('#ffffff')?.l).toBeGreaterThan(0.99);
    expect(hexToOklch('#000000')?.l).toBeLessThan(0.01);
    const red = hexToOklch('#ff0000');
    expect(red?.h).toBeGreaterThan(20);
    expect(hexToOklch('#f00')?.h).toBeCloseTo(red?.h ?? -1, 1);
    expect([hexToOklch('red'), hexToOklch('#12')]).toEqual([null, null]);

    const ramp = deriveBrandRamp('#1a7dd1');
    for (const { step } of BASE_PRIMARY_RAMP)
      expect(ramp?.[`--color-primary-${step}`]).toMatch(/^oklch\(/);
    expect(ramp?.['--primary']).toBe('#1a7dd1');
    expect(
      Number.parseFloat((deriveBrandRamp('#808080')?.['--color-primary-600'] ?? '').split(' ')[1]),
    ).toBeLessThan(0.02);
    expect(
      Number.parseFloat((deriveBrandRamp('#ff0000')?.['--color-primary-600'] ?? '').split(' ')[1]),
    ).toBeGreaterThan(0.1);
    expect(deriveBrandRamp('not-a-color')).toBeNull();
    expect(deriveBrandRamp('#62B8E2')?.['--primary-foreground']).toBe('oklch(0.2 0.02 250)');
    expect(deriveBrandRamp('#2E6DB0')?.['--primary-foreground']).toBe('oklch(1 0 0)');
    expect(contrastRatio('#62B8E2', '#ffffff')).toBeLessThan(4.5);
    expect(contrastRatio('#000000', '#ffffff')).toBeCloseTo(21, 5);
    expect(contrastRatio('nope', '#ffffff')).toBe(1);
  });

  test('current-path, menu traversal/badges, and resolveServerHead', () => {
    expect([
      samePath('/file-storage/', '/file-storage'),
      samePath('http://localhost:8300/users/admin', '/users/admin'),
      samePath('/users', '/users/admin'),
    ]).toEqual([true, true, false]);
    expect([toPath('http://x/files?q=logo#top'), toPath('/audit_log?correlation_id=abc')]).toEqual([
      '/files',
      '/audit_log',
    ]);
    expect([
      isUnder('http://localhost:8300/users/admin/add', '/users/admin'),
      isUnder('http://x/dashboard/', '/dashboard/'),
      isUnder('/users-archive', '/users'),
      isUnder('/branding/', '/users/admin'),
    ]).toEqual([true, true, false, false]);

    const child: MenuItem = { label: 'Segments', url: '/admin/newsletter/segments', icon: 'users' };
    const parent: MenuItem = {
      label: 'Campaigns',
      url: '/admin/newsletter/',
      icon: 'mail',
      children: [child],
    };
    const home = { label: 'Home', url: '/', icon: 'home' };
    expect(flattenMenu([home, parent])).toEqual([home, parent, child]);
    expect(
      findActiveItem([parent], 'https://example.test/admin/newsletter/segments/3?q=a#edit'),
    ).toBe(child);
    expect(findActiveItem([parent], '/admin/newsletter/?page=2')).toBe(parent);
    expect(findActiveItem([parent], '/admin/newsletter-archive')).toBeNull();
    expect(
      findActiveItem(
        [{ label: 'P', url: '/admin/newsletter/?long=query', icon: '' }, child],
        '/admin/newsletter/segments/3',
      ),
    ).toBe(child);
    expect(
      findActiveItem(
        [{ ...parent, url: '/admin/newsletter/segments/' }],
        '/admin/newsletter/segments/3',
      ),
    ).toBe(child);

    const props = {
      unreadCount: 7,
      notifications: { nested: { count: 150 }, zero: 0, negative: -3 },
      bad: { float: 2.5, text: '4', nan: Number.NaN, nil: null, list: [1] },
    };
    expect([
      resolveMenuBadgeCount(props, 'unreadCount'),
      resolveMenuBadgeCount(props, 'notifications.nested.count'),
    ]).toEqual([7, 150]);
    for (const p of [
      undefined,
      '',
      'missing',
      'notifications.zero',
      'notifications.negative',
      'bad.float',
      'bad.text',
      'bad.nan',
      'bad.nil.child',
      'bad.list.0',
      'notifications..unreadCount',
      'toString',
      'notifications.constructor',
    ]) {
      expect(resolveMenuBadgeCount(props, p)).toBeNull();
    }
    expect([formatBadgeCount(1), formatBadgeCount(99), formatBadgeCount(100)]).toEqual([
      '1',
      '99',
      '99+',
    ]);
    expect([
      resolveServerHead({ props: { _head: ['<meta>', 3, null] } }),
      resolveServerHead({ props: { _head: 'nope' } }),
    ]).toEqual([['<meta>'], []]);
  });
});
