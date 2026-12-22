import { configureI18n } from '@simple-module-py/i18n';
import { beforeEach, describe, expect, it } from 'vitest';
import de from '../../../../framework/hosting/simple_module_hosting/ui_locales/de.json';
import { failure } from './api-result';
import { validationMessage } from './validation-messages';

const messages = Object.fromEntries(
  Object.entries(de.validation).map(([key, value]) => [`ui.validation.${key}`, value]),
);

describe('validationMessage', () => {
  beforeEach(() => configureI18n({ locale: 'de', messages }));

  it.each([
    [{ type: 'string_too_short', ctx: { min_length: 1 }, msg: 'x' }, de.validation.required],
    [{ type: 'too_short', ctx: { min_length: 1 }, msg: 'x' }, de.validation.required],
    [
      { type: 'too_short', ctx: { min_length: 2 }, msg: 'x' },
      'Geben Sie mindestens 2 Einträge an.',
    ],
    [{ type: 'int_parsing', input: '', msg: 'x' }, de.validation.required],
    [{ type: 'string_type', input: null, msg: 'x' }, de.validation.required],
    [{ type: 'int_parsing', input: 'abc', msg: 'x' }, de.validation.integer],
    [
      { type: 'value_error', msg: 'value is not a valid email address: no @-sign.' },
      de.validation.email,
    ],
    [
      { type: 'value_error', input: '', msg: 'value is not a valid email address: empty.' },
      de.validation.required,
    ],
    [{ type: 'value_error', msg: 'Value error, Gewonnen ohne Betrag' }, 'Gewonnen ohne Betrag'],
    [{ type: 'assertion_error', msg: 'Assertion failed, zu groß' }, 'zu groß'],
    [{ type: 'greater_than', msg: 'no context' }, 'no context'],
    [
      { type: 'literal_error', ctx: { expected: "'a', 'b' or 'c'" }, msg: 'x' },
      "Wählen Sie einen dieser Werte: 'a', 'b', 'c'.",
    ],
  ])('words %o', (error, expected) => {
    expect(validationMessage(error)).toBe(expected);
  });

  it('is applied to the field errors of an API result', () => {
    const result = failure(422, {
      detail: [{ loc: ['body', 'name'], type: 'missing', msg: 'Field required' }],
    });
    expect(result.fieldErrors).toEqual({ name: de.validation.required });
  });
});
