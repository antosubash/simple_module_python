import { describe, expect, test } from 'vitest';

import { describeTypes, formatBytes } from '../file_storage/ui/utils/format';

describe('formatBytes', () => {
  test('formats integer sizes and boundaries without jumping prematurely', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(1023)).toBe('1023 B');
    expect(formatBytes(1024)).toBe('1 KB');
    expect(formatBytes(840 * 1024)).toBe('840 KB');
    expect(formatBytes(1024 * 1024 - 1)).toBe('1024 KB');
    expect(formatBytes(1024 * 1024)).toBe('1 MB');
    expect(formatBytes(100 * 1024 * 1024)).toBe('100 MB');
  });

  test('keeps one decimal when fractional GB/MB values earn it', () => {
    expect(formatBytes(Math.round(1.2 * 1024 ** 3))).toBe('1.2 GB');
    expect(formatBytes(Math.round(1.25 * 1024 * 1024))).toBe('1.3 MB');
  });
});

describe('describeTypes', () => {
  test('lists unique subtypes and keeps an empty allow-list empty', () => {
    expect(describeTypes(['application/pdf', 'image/png', 'text/csv', 'application/sql'])).toBe(
      'pdf, png, csv, sql',
    );
    expect(describeTypes(['image/png', 'application/png'])).toBe('png');
    expect(describeTypes([])).toBe('');
  });
});
