import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';

const i18nProps = vi.hoisted(() => ({
  current: { locale: 'en', supportedLocales: ['en', 'es'], messages: {} } as {
    locale: string;
    supportedLocales: string[];
    messages: Record<string, string>;
  },
}));
vi.mock('@inertiajs/react', () => ({ usePage: () => ({ props: { i18n: i18nProps.current } }) }));
vi.mock('@simple-module-py/i18n', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@simple-module-py/i18n')>();
  const labels: Record<string, string> = {
    [actual.keys.ui.switcher.label]: 'Change language',
    [actual.keys.ui.switcher.single_locale]: 'Only {locale} is enabled',
  };
  return {
    ...actual,
    useT: () => ({
      t: (k: string, v?: Record<string, string>) =>
        Object.entries(v ?? {}).reduce((s, [n, val]) => s.replace(`{${n}}`, val), labels[k] ?? k),
    }),
  };
});

import { LocaleSwitcher, useHasMultipleLocales } from './LocaleSwitcher';

function LocaleGate() {
  return <span data-testid="gate">{String(useHasMultipleLocales())}</span>;
}

describe('LocaleSwitcher and useHasMultipleLocales', () => {
  beforeEach(() => {
    i18nProps.current = { locale: 'en', supportedLocales: ['en', 'es'], messages: {} };
  });

  test('renders interactive form targeting /i18n/set-locale when multiple locales exist, else static pill', () => {
    const { container, rerender } = render(
      <>
        <LocaleSwitcher />
        <LocaleGate />
      </>,
    );
    expect(screen.getByRole('button', { name: /change language/i })).toHaveTextContent('EN');
    const form = container.querySelector('form');
    expect([form?.getAttribute('action'), form?.getAttribute('method')?.toLowerCase()]).toEqual([
      '/i18n/set-locale',
      'post',
    ]);
    expect(screen.getByTestId('gate')).toHaveTextContent('true');

    i18nProps.current = { locale: 'en', supportedLocales: ['en'], messages: {} };
    rerender(
      <>
        <LocaleSwitcher />
        <LocaleGate />
      </>,
    );
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByTitle('Only EN is enabled')).toHaveTextContent('EN');
    expect(screen.getByTestId('gate')).toHaveTextContent('false');
  });
});
