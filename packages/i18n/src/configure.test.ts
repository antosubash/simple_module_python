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
    const hasAttribute = vi.fn(() => false);
    const doc = { documentElement: { lang: 'fr', hasAttribute } };
    vi.stubGlobal('document', doc);

    const fresh = await import('./index');
    fresh.configureI18n({ locale: 'en', messages: { hello: 'Hello' } });
    expect(doc.documentElement.lang).toBe('en');

    fresh.updateI18n({ locale: 'de', messages: { hello: 'Hallo' } });
    expect(fresh.t('hello')).toBe('Hallo');
    expect(doc.documentElement.lang).toBe('de');

    fresh.configureI18n({ locale: 'fr', messages: { hello: 'Bonjour' } });
    expect(fresh.t('hello')).toBe('Bonjour');
    expect(doc.documentElement.lang).toBe('fr');
    expect(hasAttribute).toHaveBeenCalledWith('data-shell-lang');
    expect(hasAttribute).toHaveBeenCalledTimes(3);
  });

  test('keeps a server-declared lang when <html> carries data-shell-lang', async () => {
    vi.resetModules();
    const html = { lang: 'en', hasAttribute: (name: string) => name === 'data-shell-lang' };
    vi.stubGlobal('document', { documentElement: html });

    const fresh = await import('./index');
    fresh.configureI18n({ locale: 'de', messages: { hello: 'Hallo' } });
    expect(fresh.t('hello')).toBe('Hallo');
    expect(html.lang).toBe('en');

    fresh.updateI18n({ locale: 'fr', messages: { hello: 'Bonjour' } });
    expect(fresh.t('hello')).toBe('Bonjour');
    expect(html.lang).toBe('en');

    fresh.configureI18n({ locale: 'de', messages: { hello: 'Hallo' } });
    expect(fresh.t('hello')).toBe('Hallo');
    expect(html.lang).toBe('en');
  });

  test('drops the marker once an Inertia visit leaves the server-rendered page', async () => {
    vi.resetModules();
    const attrs = new Set(['data-shell-lang']);
    const html = {
      lang: 'en',
      hasAttribute: (name: string) => attrs.has(name),
      removeAttribute: (name: string) => attrs.delete(name),
    };
    vi.stubGlobal('document', { documentElement: html });
    vi.stubGlobal('location', { pathname: '/forms/contact' });

    const fresh = await import('./index');
    fresh.configureI18n({ locale: 'de', messages: { hello: 'Hallo' } });
    fresh.syncDocumentLangAfterVisit('/forms/contact?sent=1');
    expect(html.lang).toBe('en');

    fresh.syncDocumentLangAfterVisit('/dashboard/');
    expect(attrs.has('data-shell-lang')).toBe(false);
    expect(html.lang).toBe('de');

    fresh.updateI18n({ locale: 'fr', messages: { hello: 'Bonjour' } });
    expect(html.lang).toBe('fr');
  });
});

describe('portable compatibility keys', () => {
  afterEach(() => {
    vi.resetModules();
  });

  test('module, app and compatibility keys agree and translate through the public API', async () => {
    vi.resetModules();
    const { keys: appKeys } = await import('../../../host/client_app/i18n/keys.generated');
    const { keys: moduleKeys } = await import('../../../modules/users/users/pages/i18n.generated');
    const fresh = await import('./index');
    const key = moduleKeys.users.accept_invite.head_title;
    expect(key).toBe('users.accept_invite.head_title');
    expect(appKeys.users.accept_invite.head_title).toBe(key);
    expect(fresh.keys.users.accept_invite.head_title).toBe(key);
    expect(Object.keys(moduleKeys)).toEqual(['users']);
    fresh.configureI18n({ locale: 'en', messages: { [key]: 'Accept invite' } });
    expect(fresh.t(key)).toBe('Accept invite');
  });

  test('registers an app namespace on the compatibility export before old pages render', async () => {
    vi.resetModules();
    const fresh = await import('./index');
    fresh.registerTranslationKeys({ external_catalog: { title: 'external_catalog.title' } });
    expect(Reflect.get(fresh.keys, 'external_catalog')).toEqual({
      title: 'external_catalog.title',
    });
  });
});
