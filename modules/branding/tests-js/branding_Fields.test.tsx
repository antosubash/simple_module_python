import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';

configureI18n({
  locale: 'en',
  messages: {
    'branding.manage.primary_color_label': 'Primary colour',
    'branding.manage.primary_color_invalid': 'Enter a hex colour',
    'branding.manage.preview_signin_heading': 'Sign in',
    'branding.manage.preview_signin_action': 'Sign in now',
    'branding.manage.preset_label': 'Presets',
  },
});

import { useState } from 'react';
import { type PreviewBrand, previewInk } from '../branding/ui/components/BrandingPreview';
import { ColorField } from '../branding/ui/components/ColorField';
import { type BrandingForm, countBrandingChanges } from '../branding/ui/components/dirty';
import { isValidColor, normalizeHex } from '../branding/ui/components/hex';
import { PresetField } from '../branding/ui/components/PresetField';
import { SignInPreview } from '../branding/ui/components/PreviewSurfaces';

function ColorHarness({ initial }: { initial: string }) {
  const [value, setValue] = useState(initial);
  return <ColorField value={value} fallback="#0f766e" onChange={setValue} />;
}

const BRAND: PreviewBrand = {
  appName: 'Acme',
  accent: '#f5f5f5',
  logoUrl: null,
  logoDarkUrl: null,
  bannerMessage: '',
  footerText: '',
  footerLinks: [],
  menuLabels: [],
};

const BASELINE: BrandingForm = {
  appName: 'Acme Admin',
  color: '#0f766e',
  designPack: '',
  bannerMessage: '',
  bannerSeverity: 'info',
  footerText: '© 2026 Acme Corp',
  footerLinks: [{ label: 'Privacy', href: '/privacy' }],
  loginHeading: '',
  loginTagline: '',
};

describe('branding fields and dirty tracking', () => {
  test('normalizeHex validates values and ColorField normalizes on blur', () => {
    expect(normalizeHex('F5F5F5')).toBe('#f5f5f5');
    expect(normalizeHex('#ABC')).toBe('#aabbcc');
    expect(normalizeHex('#zzz')).toBeNull();
    expect(isValidColor('')).toBe(true);
    expect(isValidColor('12345')).toBe(false);

    const { container } = render(<ColorHarness initial="" />);
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: '#zzz' } });
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a hex colour');
    expect(container.querySelector('input[type="color"]')).toHaveValue('#0f766e');
    fireEvent.change(input, { target: { value: 'F5F5F5' } });
    fireEvent.blur(input);
    expect(input).toHaveValue('#f5f5f5');
  });

  test('preview ink adapts for light vs dark accent colors', () => {
    expect(previewInk('#f5f5f5')).not.toBe(previewInk('#0f766e'));
    expect(previewInk('#0f766e')).toBe('oklch(1 0 0)');
    render(<SignInPreview brand={BRAND} />);
    expect(screen.getByText('Sign in now').style.color).toBe(previewInk('#f5f5f5'));
  });

  test('countBrandingChanges counts fields, link reorder, and banner severity only with message', () => {
    expect(countBrandingChanges({ ...BASELINE }, BASELINE)).toBe(0);
    expect(countBrandingChanges({ ...BASELINE, bannerSeverity: 'danger' }, BASELINE)).toBe(0);
    expect(
      countBrandingChanges(
        { ...BASELINE, bannerMessage: 'Heads up', bannerSeverity: 'danger' },
        { ...BASELINE, bannerMessage: 'Heads up' },
      ),
    ).toBe(1);
    expect(
      countBrandingChanges(
        {
          ...BASELINE,
          appName: 'Acme',
          color: '#4f46e5',
          footerLinks: [
            { label: 'Privacy', href: '/privacy' },
            { label: 'Status', href: '/status' },
          ],
          loginHeading: 'Welcome',
        },
        BASELINE,
      ),
    ).toBe(4);
  });

  test('PresetField marks active swatch and stages selection without fetching', () => {
    const onSelect = vi.fn();
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    render(
      <PresetField
        options={[
          { key: 'emerald', label: 'emerald', swatch: '#0f766e' },
          { key: 'slate', label: 'slate', swatch: '#475569' },
        ]}
        activeColor="#0F766E"
        onSelect={onSelect}
        disabled={false}
      />,
    );
    expect(screen.getByRole('button', { name: 'emerald' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'slate' }));
    expect(onSelect).toHaveBeenCalledWith('#475569');
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });
});
