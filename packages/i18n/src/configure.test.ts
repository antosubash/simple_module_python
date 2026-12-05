import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { configureI18n, t } from './index';

describe('configureI18n', () => {
  beforeEach(() => {
    configureI18n({
      locale: 'en',
      messages: {
        hello: 'Hello',
        greeting: 'Hello, {name}',
        items_one: '{count} item',
        items_other: '{count} items',
      },
    });
  });

  test('returns string for known key', () => {
    expect(t('hello')).toBe('Hello');
  });

  test('interpolates named placeholders', () => {
    expect(t('greeting', { name: 'Ana' })).toBe('Hello, Ana');
  });

  test('picks _one variant for count=1', () => {
    expect(t('items', { count: 1 })).toBe('1 item');
  });

  test('picks _other variant for count>1', () => {
    expect(t('items', { count: 5 })).toBe('5 items');
  });

  test('returns the key when unknown', () => {
    expect(t('missing.key' as unknown as never)).toBe('missing.key');
  });
});

describe('updateI18n', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  test('syncs documentElement.lang on first boot and on locale switch', async () => {
    vi.resetModules();
    const doc = { documentElement: { lang: 'fr' } };
    vi.stubGlobal('document', doc);

    const fresh = await import('./index');
    fresh.configureI18n({ locale: 'en', messages: { hello: 'Hello' } });
    expect(doc.documentElement.lang).toBe('en');

    fresh.updateI18n({ locale: 'de', messages: { hello: 'Hallo' } });
    expect(fresh.t('hello')).toBe('Hallo');
    expect(doc.documentElement.lang).toBe('de');
  });

  test('keeps a server-declared lang when <html> carries data-shell-lang', async () => {
    vi.resetModules();
    const html = { lang: 'en', hasAttribute: (name: string) => name === 'data-shell-lang' };
    vi.stubGlobal('document', { documentElement: html });

    const fresh = await import('./index');
    fresh.configureI18n({ locale: 'de', messages: { hello: 'Hallo' } });
    expect(html.lang).toBe('en');

    fresh.updateI18n({ locale: 'fr', messages: { hello: 'Bonjour' } });
    expect(fresh.t('hello')).toBe('Bonjour');
    expect(html.lang).toBe('en');
  });
});
