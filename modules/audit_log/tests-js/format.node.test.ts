import { describe, expect, test } from 'vitest';
import {
  COMPUTED_BY_DATABASE,
  formatChangePair,
  formatChangeValue,
  formatDateRange,
  formatEntryTime,
  parseIsoDate,
  toIsoDate,
} from '../audit_log/ui/components/format';

describe('audit_log format helpers', () => {
  test('formatEntryTime renders local d MMM HH:mm:ss and passes through invalid input', () => {
    expect(formatEntryTime(new Date(2026, 7, 5, 9, 3, 40).toISOString())).toBe('5 Aug 09:03:40');
    expect(formatEntryTime(new Date(2026, 7, 19, 0, 0, 0).toISOString())).toBe('19 Aug 00:00:00');
    expect(formatEntryTime('not a time')).toBe('not a time');
  });

  test('parseIsoDate/toIsoDate stay local and reject datetimes', () => {
    const parsed = parseIsoDate('2026-08-19');
    expect([parsed?.getFullYear(), parsed?.getMonth(), parsed?.getDate()]).toEqual([2026, 7, 19]);
    expect(toIsoDate(new Date(2026, 7, 1))).toBe('2026-08-01');
    expect(parseIsoDate('2026-08-19T10:00')).toBeNull();
    expect(parseIsoDate('')).toBeNull();
  });

  test('formatDateRange handles closed, open-ended, and empty ranges', () => {
    expect(formatDateRange('2026-08-01', '2026-08-19')).toBe('01 Aug – 19 Aug');
    expect(formatDateRange('2026-08-01', null)).toBe('01 Aug –');
    expect(formatDateRange(null, '2026-08-19')).toBe('– 19 Aug');
    expect(formatDateRange(null, null)).toBe('');
  });

  test('formatChangeValue/Pair distinguish null, empty string, timestamps, and DB sentinel', () => {
    expect(formatChangeValue(null)).toBe('null');
    expect(formatChangeValue(undefined)).toBe('null');
    expect(formatChangeValue('')).toBe('""');
    expect(formatChangePair(true, false)).toBe('true → false');
    expect(formatChangeValue(new Date(2026, 8, 3, 9, 13, 59).toISOString())).toBe('3 Sep 09:13:59');
    expect(formatChangePair('2026-09-03T09:13:59', '2026-09-03T09:14:00.123456')).toBe(
      '3 Sep 09:13:59 → 3 Sep 09:14:00',
    );
    expect(formatChangeValue('2026-09-03')).toBe('"2026-09-03"');
    expect(formatChangeValue('backup 2026-09-03T09:13:59 done')).toBe(
      '"backup 2026-09-03T09:13:59 done"',
    );
    expect(formatChangeValue(COMPUTED_BY_DATABASE, 'computed by the database')).toBe(
      'computed by the database',
    );
    expect(formatChangePair(3, COMPUTED_BY_DATABASE, 'computed')).toBe('3 → computed');
    expect(formatChangeValue(COMPUTED_BY_DATABASE)).toBe('"<computed by database>"');
  });
});
