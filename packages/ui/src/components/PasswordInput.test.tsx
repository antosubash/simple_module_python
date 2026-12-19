import '@testing-library/jest-dom/vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, test } from 'vitest';
import { PasswordInput } from './PasswordInput';
import { scorePassword } from './PasswordStrength';

describe('PasswordInput and scorePassword', () => {
  test('toggles password visibility, avoids submit, and forwards props', async () => {
    const user = userEvent.setup();
    render(
      <PasswordInput
        showLabel="Show"
        hideLabel="Hide"
        aria-label="Password"
        defaultValue="hunter2"
        className="border-destructive"
        required
        autoComplete="new-password"
      />,
    );
    const field = screen.getByLabelText('Password');
    const toggle = () => screen.getByRole('button');
    expect([
      field.getAttribute('type'),
      field.getAttribute('autocomplete'),
      toggle().getAttribute('type'),
      toggle().textContent,
    ]).toEqual(['password', 'new-password', 'button', 'Show']);
    expect(field).toBeRequired();
    expect(field.className).toContain('border-destructive');
    expect(field.className).toContain('pr-16');

    await user.click(toggle());
    expect([field.getAttribute('type'), toggle().textContent]).toEqual(['text', 'Hide']);
    await user.click(toggle());
    expect([field.getAttribute('type'), toggle().textContent]).toEqual(['password', 'Show']);
  });

  it('scores empty, weak, ok, and strong passwords without rewarding length alone', () => {
    expect([
      scorePassword('').level,
      scorePassword('abc').level,
      scorePassword('Aa1!Aa1').level,
      scorePassword('1234567890123456').level,
      scorePassword('abcdefghijklmnop').level,
      scorePassword('password1').level,
      scorePassword('Password1234').level,
      scorePassword('correct-horse1').level,
    ]).toEqual(['none', 'weak', 'weak', 'weak', 'weak', 'ok', 'strong', 'strong']);
  });
});
