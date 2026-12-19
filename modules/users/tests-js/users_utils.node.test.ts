import { describe, expect, it, test } from 'vitest';
import { deriveState } from '../users/admin/components/user-list-item';
import {
  livePasswordIssue,
  mapRegisterError,
  meetsPasswordPolicy,
  passwordPolicyIssue,
} from '../users/auth_local/registerErrors';
import { isPlausibleEmail, parseInviteEmails } from '../users/pages/Users/invite-emails';

describe('deriveState', () => {
  const INVITED_AT = '2026-09-01T00:00:00Z';

  test('mirrors server user_state rules with disabled precedence and invited split', () => {
    const cases: Array<[boolean, boolean, string | null, string]> = [
      [true, true, null, 'active'],
      [true, true, INVITED_AT, 'active'],
      [true, false, INVITED_AT, 'invited'],
      [true, false, null, 'unverified'],
      [false, true, null, 'disabled'],
      [false, false, INVITED_AT, 'disabled'],
    ];
    for (const [isActive, isVerified, invitedAt, expected] of cases) {
      expect(deriveState(isActive, isVerified, invitedAt)).toBe(expected);
    }
  });
});

describe('invite email validation', () => {
  test('parses separators and classifies plausible addresses', () => {
    expect(parseInviteEmails('one@example.com; two@example.com\nthree@example.com')).toEqual([
      'one@example.com',
      'two@example.com',
      'three@example.com',
    ]);
    expect(isPlausibleEmail('teammate@example.com')).toBe(true);
    for (const bad of ['not-an-email', 'missing-domain@', 'missing-tld@example']) {
      expect(isPlausibleEmail(bad)).toBe(false);
    }
  });
});

describe('registerErrors', () => {
  it('maps duplicate email, password reasons, 422 locs, and generic fallbacks', () => {
    expect(mapRegisterError({ detail: 'REGISTER_USER_ALREADY_EXISTS' })).toEqual({
      field: 'email',
      code: 'exists',
    });

    const reason = (r: string) =>
      mapRegisterError({ detail: { code: 'REGISTER_INVALID_PASSWORD', reason: r } });
    expect(reason('Password must be at least 8 characters, not counting spaces').code).toBe(
      'password_length',
    );
    expect(reason('Password cannot contain your email').code).toBe('password_contains_email');
    expect(reason('Password cannot be all numbers').code).toBe('password_numeric');
    expect(reason('something new').code).toBe('password_invalid');
    expect(reason('x').field).toBe('password');

    expect(
      mapRegisterError({ detail: [{ loc: ['body', 'email'], msg: 'bad', type: 'value_error' }] }),
    ).toEqual({ field: 'email', code: 'email_invalid' });
    expect(mapRegisterError({ detail: [{ loc: ['body', 'password'], msg: 'x' }] }).field).toBe(
      'password',
    );
    expect(mapRegisterError({})).toEqual({ field: 'form', code: 'failed' });
    expect(mapRegisterError(null).code).toBe('failed');
  });

  it('evaluates meetsPasswordPolicy, passwordPolicyIssue, and livePasswordIssue consistently', () => {
    expect(meetsPasswordPolicy('short1', 'a@b.co')).toBe(false);
    expect(meetsPasswordPolicy('12345678', 'a@b.co')).toBe(false);
    expect(meetsPasswordPolicy('a@b.co', 'a@b.co')).toBe(false);
    expect(meetsPasswordPolicy('longenough', 'a@b.co')).toBe(true);

    expect(passwordPolicyIssue('short1', 'a@b.co')).toBe('password_length');
    expect(passwordPolicyIssue('        ', 'a@b.co')).toBe('password_length');
    expect(passwordPolicyIssue('qa@example.com', 'qa@example.com')).toBe('password_contains_email');
    expect(passwordPolicyIssue('12345678', 'a@b.co')).toBe('password_numeric');
    expect(passwordPolicyIssue('longenough', 'a@b.co')).toBeNull();

    expect(livePasswordIssue('1234', 'a@b.co')).toBeNull();
    expect(livePasswordIssue('        ', 'a@b.co')).toBe('password_length');
    expect(livePasswordIssue('example.com', 'qa@example.com')).toBe('password_contains_email');
    expect(livePasswordIssue('12345678', 'a@b.co')).toBe('password_numeric');
  });
});
