import { afterEach, describe, expect, test } from 'vitest';
import { formatTitle, setTitleAppName } from './app-title';
import {
  formatClock,
  formatDayMonth,
  formatDayMonthTime,
  formatDayMonthYear,
  shortMonth,
} from './date-format';
import { initials } from './initials';
import {
  ageOf,
  isStale,
  RELATIVE_AGE_KEYS,
  RELATIVE_UNTIL_KEYS,
  relativeAge,
  relativeUntil,
  STALE_AFTER_MS,
  timeUntil,
} from './relative-time';
import { describeUserAgent } from './user-agent';

describe('lib-formatting', () => {
  afterEach(() => setTitleAppName(null));

  test('formatTitle, date-format, and initials', () => {
    expect([formatTitle('Dashboard'), formatTitle(), formatTitle('')]).toEqual([
      'Dashboard — SimpleModule',
      'SimpleModule',
      'SimpleModule',
    ]);
    setTitleAppName('  Acme  ');
    expect([formatTitle('Dashboard'), formatTitle()]).toEqual(['Dashboard — Acme', 'Acme']);
    setTitleAppName('   ');
    expect(formatTitle('X')).toBe('X — SimpleModule');
    setTitleAppName(null);
    expect(formatTitle('X')).toBe('X — SimpleModule');

    expect(shortMonth(new Date(2026, 8, 3))).toBe('Sep');
    expect(
      new Set(Array.from({ length: 12 }, (_, m) => shortMonth(new Date(2026, m, 1)).length)),
    ).toEqual(new Set([3]));
    expect([
      formatDayMonth(new Date(2026, 7, 5)),
      formatDayMonth(new Date(2026, 7, 5), { pad: true }),
    ]).toEqual(['5 Aug', '05 Aug']);
    expect([
      formatClock(new Date(2026, 7, 19, 9, 3, 40)),
      formatClock(new Date(2026, 7, 19, 0, 0, 0)),
    ]).toEqual(['09:03:40', '00:00:00']);
    expect([
      formatDayMonthTime(new Date(2026, 8, 3, 9, 13, 59).toISOString()),
      formatDayMonthTime('bad'),
    ]).toEqual(['3 Sep 09:13:59', 'bad']);
    expect([
      formatDayMonthYear(new Date(2026, 2, 12).toISOString(), '—'),
      formatDayMonthYear(null, '—'),
      formatDayMonthYear('bad', '—'),
    ]).toEqual(['12 Mar 2026', '—', '—']);

    expect([
      initials('Dana Rivera'),
      initials('ada b. lovelace'),
      initials('admin'),
      initials('x'),
      initials('Dana Rivera', 'rob@example.com'),
      initials('   ', 'rob@example.com'),
      initials(null, 'r@example.com'),
      initials(),
    ]).toEqual(['DR', 'AL', 'AD', 'X', 'DR', 'RO', 'R', '?']);
  });

  test('relative-time buckets and describeUserAgent', () => {
    const MIN = 60_000;
    const HOUR = 60 * MIN;
    const DAY = 24 * HOUR;
    const now = Date.parse('2026-08-19T12:00:00Z');
    expect(relativeAge(-5_000)).toEqual({ key: RELATIVE_AGE_KEYS.justNow });
    expect(relativeAge(10_000)).toEqual({ key: RELATIVE_AGE_KEYS.seconds, count: 10 });
    expect(relativeAge(MIN)).toEqual({ key: RELATIVE_AGE_KEYS.minutes, count: 1 });
    expect(relativeAge(5 * HOUR)).toEqual({ key: RELATIVE_AGE_KEYS.hours, count: 5 });
    expect(relativeAge(29 * DAY)).toEqual({ key: RELATIVE_AGE_KEYS.days, count: 29 });
    expect(relativeAge(30 * DAY)).toEqual({ key: RELATIVE_AGE_KEYS.months, count: 1 });
    expect(relativeAge(365 * DAY)).toEqual({ key: RELATIVE_AGE_KEYS.years, count: 1 });
    expect(relativeAge(Number.NaN)).toEqual({ key: RELATIVE_AGE_KEYS.unknown });
    expect([isStale(STALE_AFTER_MS - 1), isStale(STALE_AFTER_MS), isStale(Number.NaN)]).toEqual([
      false,
      true,
      false,
    ]);
    expect([ageOf('2026-08-19T11:59:30Z', now), ageOf('2026-08-19T12:00:30Z', now)]).toEqual([
      30_000, 0,
    ]);
    expect([
      timeUntil('2026-08-19T12:00:30Z', now),
      timeUntil('2026-08-19T11:59:30Z', now),
    ]).toEqual([30_000, -30_000]);
    expect([Number.isNaN(ageOf('bad', now)), Number.isNaN(timeUntil(undefined, now))]).toEqual([
      true,
      true,
    ]);
    expect(relativeUntil(0)).toEqual({ key: RELATIVE_UNTIL_KEYS.expired });
    expect(relativeUntil(30_000)).toEqual({ key: RELATIVE_UNTIL_KEYS.minutes, count: 1 });
    expect(relativeUntil(23 * HOUR)).toEqual({ key: RELATIVE_UNTIL_KEYS.hours, count: 23 });
    expect(relativeUntil(10 * DAY)).toEqual({ key: RELATIVE_UNTIL_KEYS.days, count: 10 });
    expect(relativeUntil(Number.NaN)).toEqual({ key: RELATIVE_AGE_KEYS.unknown });

    expect(
      describeUserAgent(
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/128.0.0.0 Safari/537.36',
      ),
    ).toEqual({ browser: 'Chrome', os: 'macOS' });
    expect(
      describeUserAgent(
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/17.5 Safari/605.1.15',
      ),
    ).toEqual({ browser: 'Safari', os: 'macOS' });
    expect(
      describeUserAgent(
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/128.0.0.0 Safari/537.36 Edg/128.0.0.0',
      ),
    ).toEqual({ browser: 'Edge', os: 'Windows' });
    expect(describeUserAgent('Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Firefox/130.0')).toEqual({
      browser: 'Firefox',
      os: 'Linux',
    });
    expect(
      describeUserAgent('Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/140.0.0.0 Safari/537.36'),
    ).toEqual({ browser: 'Chrome', os: 'Linux' });
    expect([
      describeUserAgent('curl/8.6.0'),
      describeUserAgent(''),
      describeUserAgent(undefined),
    ]).toEqual([null, null, null]);
  });
});
