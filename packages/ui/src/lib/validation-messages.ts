/**
 * End-user wording for the errors of a FastAPI/Pydantic 422 body.
 *
 * Pydantic's own text is written for developers and is always English. The
 * common error types map to `ui.validation.*`; any other error keeps its
 * message without Pydantic's prefix. Inertia form posts get the same texts from
 * the server (`simple_module_hosting.error_handling.validation_messages`).
 */
import { keys, type TranslationKey, t } from '@simple-module-py/i18n';

export interface ValidationDetail {
  loc?: (string | number)[];
  msg?: unknown;
  type?: string;
  input?: unknown;
  ctx?: Record<string, unknown>;
}

const PREFIX = /^(Value error|Assertion failed), /;
const OR = /(['\d]) or (?=['\d-])/g; // no lookbehind: older Safari fails on the whole bundle
const EMAIL = 'value is not a valid email address';

/** Pydantic prefixes a validator's own message with "Value error, ". */
export function stripValueErrorPrefix(message: string): string {
  return message.replace(PREFIX, '');
}

/** type -> [key, name of the ctx entry the text needs]. Lazy: test doubles of the i18n package have no `ui` keys. */
function messageKeys(): Record<string, [TranslationKey, string?]> {
  const k = keys.ui.validation;
  return {
    missing: [k.required],
    greater_than: [k.greater_than, 'gt'],
    greater_than_equal: [k.greater_than_equal, 'ge'],
    less_than: [k.less_than, 'lt'],
    less_than_equal: [k.less_than_equal, 'le'],
    int_parsing: [k.integer],
    int_type: [k.integer],
    int_from_float: [k.integer],
    float_parsing: [k.number],
    float_type: [k.number],
    decimal_parsing: [k.number],
    decimal_type: [k.number],
    bool_parsing: [k.boolean],
    string_too_short: [k.string_too_short, 'min_length'],
    string_too_long: [k.string_too_long, 'max_length'],
    too_short: [k.too_short, 'min_length'],
    too_long: [k.too_long, 'max_length'],
    date_parsing: [k.date],
    date_type: [k.date],
    date_from_datetime_parsing: [k.date],
    datetime_parsing: [k.datetime],
    datetime_type: [k.datetime],
    datetime_from_date_parsing: [k.datetime],
    url_parsing: [k.url],
    url_scheme: [k.url_scheme, 'expected_schemes'],
    literal_error: [k.choice, 'expected'],
    enum: [k.choice, 'expected'],
    json_invalid: [k.json],
  };
}

function isBlank(error: ValidationDetail, type: string): boolean {
  if (/^(string_)?too_short$/.test(type) && error.ctx?.min_length === 1) return true;
  return /_(parsing|type)$/.test(type) && (error.input === null || error.input === '');
}

/** `t(key)`, or `fallback` when the catalog lacks the key (an older host, a test without i18n). */
function translated(
  key: TranslationKey,
  fallback: string,
  params: Record<string, unknown> = {},
): string {
  const text = t(key, params);
  return !text || text === key ? fallback : text;
}

/** The text a person filling in the form should see for one 422 error. */
export function validationMessage(error: ValidationDetail): string {
  const message = stripValueErrorPrefix(typeof error?.msg === 'string' ? error.msg : '');
  const type = error?.type;
  if (!type) return message;
  if (isBlank(error, type)) return translated(keys.ui.validation.required, message);
  if (type === 'value_error') {
    if (!message.startsWith(EMAIL)) return message;
    // An empty email box is a missing value, not a malformed address.
    return translated(
      error.input === '' ? keys.ui.validation.required : keys.ui.validation.email,
      message,
    );
  }
  const known = messageKeys();
  if (!Object.hasOwn(known, type)) return message;
  const [key, context] = known[type];
  const value = context ? error.ctx?.[context] : undefined;
  if (context && typeof value !== 'string' && typeof value !== 'number') return message;
  // Pydantic joins choices with an English "or": "'a', 'b' or 'c'".
  const expected = String(value).replace(OR, '$1, ');
  return translated(key, message, { limit: value, expected });
}
