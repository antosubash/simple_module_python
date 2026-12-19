import { configureI18n } from '@simple-module-py/i18n';
import { describe, expect, it, test } from 'vitest';
import de from '../settings/locales/de.json';
import en from '../settings/locales/en.json';
import { splitValidationErrors } from '../settings/ui/components/validation-errors';
import { groupSlug, humanize, settingsText, titleCollator } from '../settings/ui/utils/field-text';

function flatten(catalog: object, prefix = 'settings'): Record<string, string> {
  return Object.fromEntries(
    Object.entries(catalog).flatMap(([key, value]) =>
      typeof value === 'string'
        ? [[`${prefix}.${key}`, value]]
        : Object.entries(flatten(value, `${prefix}.${key}`)),
    ),
  );
}

describe('splitValidationErrors', () => {
  it('routes located, empty-loc, nested-loc, unmapped-loc, string, and invalid details', () => {
    expect(splitValidationErrors([{ loc: ['a'], msg: 'Value error, too big' }])).toEqual({
      fields: { a: 'too big' },
      form: [],
    });
    expect(splitValidationErrors([{ loc: [], msg: 'Value error, timeout exceeds lease' }])).toEqual(
      { fields: {}, form: ['timeout exceeds lease'] },
    );
    expect(splitValidationErrors([{ loc: ['body', 'types', 0], msg: 'bad' }], ['types'])).toEqual({
      fields: { types: '0: bad' },
      form: [],
    });
    expect(splitValidationErrors([{ loc: ['value'], msg: 'too long' }], ['types'])).toEqual({
      fields: {},
      form: ['value: too long'],
    });
    expect(splitValidationErrors('nope')).toEqual({ fields: {}, form: ['nope'] });
    expect(splitValidationErrors(null)).toEqual({ fields: {}, form: [] });
  });

  it.each([
    ['en', en],
    ['de', de],
  ] as const)(
    'translates Pydantic types, nested errors, and fallbacks in %s',
    (locale, catalog) => {
      configureI18n({ locale, messages: flatten(catalog) });

      const cases = [
        ['greater_than', { gt: 0 }, 'Must be greater than 0.', 'Muss größer als 0 sein.'],
        ['less_than_equal', { le: 0 }, 'Must be at most 0.', 'Darf höchstens 0 sein.'],
        ['int_parsing', {}, 'Enter a whole number.', 'Geben Sie eine ganze Zahl ein.'],
        ['float_parsing', {}, 'Enter a number.', 'Geben Sie eine Zahl ein.'],
        ['bool_parsing', {}, 'Enter true or false.', 'Geben Sie true oder false ein.'],
        ['missing', {}, 'This field is required.', 'Dieses Feld ist erforderlich.'],
        [
          'string_too_short',
          { min_length: 2 },
          'Use at least 2 characters.',
          'Verwenden Sie mindestens 2 Zeichen.',
        ],
        [
          'url_scheme',
          { expected_schemes: "'http'" },
          "Use a URL with one of these schemes: 'http'.",
          "Verwenden Sie eine URL mit einem dieser Schemata: 'http'.",
        ],
        [
          'enum',
          { expected: '1, 2' },
          'Choose one of: 1, 2.',
          'Wählen Sie einen dieser Werte: 1, 2.',
        ],
        ['json_invalid', { error: 'err' }, 'Enter valid JSON.', 'Geben Sie gültiges JSON ein.'],
      ] as const;

      for (const [type, ctx, english, german] of cases) {
        expect(
          splitValidationErrors([{ loc: ['body', 'setting'], type, ctx, msg: 'Pydantic' }]),
        ).toEqual({
          fields: { setting: locale === 'en' ? english : german },
          form: [],
        });
      }

      expect(
        splitValidationErrors(
          [
            { loc: ['body', 'items', 0], type: 'int_parsing', msg: 'bad' },
            { loc: ['items', 1], type: 'int_from_float', msg: 'bad' },
            { loc: [], type: 'missing', msg: 'Field required' },
          ],
          ['items'],
        ),
      ).toEqual({
        fields: {
          items:
            locale === 'en'
              ? '0: Enter a whole number.; 1: Enter a whole number.'
              : '0: Geben Sie eine ganze Zahl ein.; 1: Geben Sie eine ganze Zahl ein.',
        },
        form: [locale === 'en' ? 'This field is required.' : 'Dieses Feld ist erforderlich.'],
      });

      expect(
        splitValidationErrors([{ loc: ['host'], type: 'toString', msg: 'Keep me' }]).fields.host,
      ).toBe('Keep me');
      expect(
        splitValidationErrors([
          { loc: ['size'], type: 'greater_than_equal', msg: 'Input should be at least 1' },
        ]).fields.size,
      ).toBe('Input should be at least 1');
    },
  );
});

describe('field-text helpers', () => {
  test('humanize, groupSlug, settingsText fallback chain, and titleCollator', () => {
    expect(humanize('smtp_tls_mode')).toBe('SMTP TLS mode');
    expect(humanize('s3_endpoint_url')).toBe('S3 endpoint URL');
    expect(groupSlug(' Google OAuth ')).toBe('google_oauth');

    const catalog: Record<string, string> = {
      'mail.settings_form.title': 'Mail',
      'mail.settings_form.fields.smtp_host.label': 'SMTP server',
      'mail.settings_form.fields.smtp_host.help': 'Host name.',
      'mail.settings_form.fields.backend.choices.console': 'Console (log only)',
      'mail.settings_form.groups.demo': 'Demo',
      'hosting.settings_form.title': 'Application',
      'host.settings_form.fields.app_name.label': 'Site name',
    };
    const mail = settingsText('mail', (k) => catalog[k]);
    expect(mail.title()).toBe('Mail');
    expect(mail.label({ name: 'smtp_host', title: 'Ignored' })).toBe('SMTP server');
    expect(mail.help({ name: 'smtp_host', description: 'Ignored' })).toBe('Host name.');
    expect(mail.group('Demo')).toBe('Demo');
    expect(mail.label({ name: 'smtp_port', title: 'Port' })).toBe('Port');
    expect(mail.label({ name: 'smtp_tls_mode' })).toBe('SMTP TLS mode');
    expect(mail.help({ name: 'smtp_tls_mode', description: '' })).toBeUndefined();
    expect(mail.choice({ name: 'backend' }, 'console')).toBe('Console (log only)');
    expect(mail.choice({ name: 'backend' }, 'a.b')).toBe('a.b');

    const host = settingsText('host', (k) => catalog[k]);
    expect(host.title()).toBe('Application');
    expect(host.label({ name: 'app_name' })).toBe('Site name');

    expect(() => titleCollator('not a locale!!')).not.toThrow();
    expect(['b', 'a'].sort(titleCollator('de_DE').compare)).toEqual(['a', 'b']);
  });
});
