import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

const reload = vi.hoisted(() => vi.fn());
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children }: { children: React.ReactNode }) => <a href="/x">{children}</a>,
  router: { reload },
  usePage: () => ({ props: {} }),
}));
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({ AdminLayout: () => null }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import Manage from '../branding/pages/Manage';
import { BrandingPreview, type PreviewBrand } from '../branding/ui/components/BrandingPreview';
import { SignInPreview } from '../branding/ui/components/PreviewSurfaces';

function props() {
  return {
    auth: { permissions: ['branding.manage'] },
    branding: { appName: 'Acme' },
  } as unknown as ComponentProps<typeof Manage>;
}

function stub(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('branding Manage publish', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('PUTs the form as JSON, toasts and reloads', async () => {
    const fetchMock = stub(200, {});
    render(<Manage {...props()} />);
    fireEvent.change(screen.getByLabelText(keys.branding.manage.app_name_label), {
      target: { value: 'Globex' },
    });
    fireEvent.click(screen.getByRole('button', { name: keys.branding.manage.publish }));

    await waitFor(() => expect(reload).toHaveBeenCalled());
    const [req] = fetchMock.mock.calls[0] as unknown as [Request];
    expect(req.method).toBe('PUT');
    expect(new URL(req.url).pathname).toBe('/api/branding/');
    expect((await req.json()).app_name).toBe('Globex');
    expect(toast.success).toHaveBeenCalledWith(keys.branding.manage.saved_toast);
  });

  it('reconciles trimmed login copy returned by PUT so saved fields stay clean', async () => {
    stub(200, {
      app_name: 'Acme',
      primary_color: '',
      design_pack: '',
      banner_message: '',
      banner_severity: 'info',
      footer_text: '',
      footer_links: [],
      login_heading: 'Welcome',
      login_tagline: 'Sign in here',
    });
    render(<Manage {...props()} />);
    const headingInput = screen.getByLabelText(keys.branding.manage.login_heading_label);
    const taglineInput = screen.getByLabelText(keys.branding.manage.login_tagline_label);
    fireEvent.change(headingInput, { target: { value: '  Welcome  ' } });
    fireEvent.change(taglineInput, { target: { value: '  Sign in here  ' } });
    fireEvent.click(screen.getByRole('button', { name: keys.branding.manage.publish }));

    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(headingInput).toHaveValue('Welcome');
    expect(taglineInput).toHaveValue('Sign in here');
  });

  it('shows the server detail after the translated prefix on failure', async () => {
    stub(400, { detail: 'bad colour' });
    render(<Manage {...props()} />);
    fireEvent.change(screen.getByLabelText(keys.branding.manage.app_name_label), {
      target: { value: 'Globex' },
    });
    fireEvent.click(screen.getByRole('button', { name: keys.branding.manage.publish }));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.error).toHaveBeenCalledWith(`${keys.branding.manage.error_toast}: bad colour`);
    expect(reload).not.toHaveBeenCalled();
  });

  it('disables publish and shows an inline error when app name is cleared', () => {
    render(<Manage {...props()} />);
    const input = screen.getByLabelText(keys.branding.manage.app_name_label);
    const publishBtn = screen.getByRole('button', { name: keys.branding.manage.publish });

    fireEvent.change(input, { target: { value: '   ' } });
    expect(publishBtn).toBeDisabled();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByRole('alert')).toHaveTextContent(keys.branding.manage.app_name_required);

    fireEvent.change(input, { target: { value: '\u0085' } });
    expect(publishBtn).toBeDisabled();

    fireEvent.change(input, { target: { value: '\u001c' } });
    expect(publishBtn).toBeDisabled();

    fireEvent.change(input, { target: { value: '\ufeff' } });
    expect(publishBtn).toBeEnabled();

    fireEvent.change(input, { target: { value: 'Globex' } });
    expect(publishBtn).toBeEnabled();
    expect(input).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('gives each ImageDropzones file input an accessible label and stacks LoginCopyField', () => {
    render(<Manage {...props()} />);
    for (const labelKey of [
      keys.branding.manage.logo_label,
      keys.branding.manage.logo_dark_label,
      keys.branding.manage.favicon_label,
    ]) {
      const fileInput = document.querySelector(`input[type="file"][aria-label="${labelKey}"]`);
      expect(fileInput).toBeInTheDocument();
    }

    const headingInput = screen.getByLabelText(keys.branding.manage.login_heading_label);
    const taglineInput = screen.getByLabelText(keys.branding.manage.login_tagline_label);
    const stack = headingInput.closest('.space-y-3');
    expect(stack).toBeInTheDocument();
    expect(stack).toContainElement(taglineInput);
    expect(stack).not.toHaveClass('sm:grid-cols-2');
  });

  it('omits framework footer links in previews when footerLinks is empty', () => {
    const baseBrand: PreviewBrand = {
      appName: 'Acme',
      accent: '#2563eb',
      logoUrl: null,
      logoDarkUrl: null,
      bannerMessage: '',
      footerText: '',
      footerLinks: [],
      menuLabels: [],
    };
    const { rerender } = render(
      <>
        <BrandingPreview brand={baseBrand} />
        <SignInPreview brand={baseBrand} />
      </>,
    );
    expect(screen.queryByText(/Docs · Changelog · GitHub/)).not.toBeInTheDocument();

    const withLinks: PreviewBrand = {
      ...baseBrand,
      footerLinks: [{ label: 'Status', href: '/status' }],
    };
    rerender(
      <>
        <BrandingPreview brand={withLinks} />
        <SignInPreview brand={withLinks} />
      </>,
    );
    // Only the app preview renders footer links; the live login screen omits them.
    expect(screen.getAllByText('Status')).toHaveLength(1);

    rerender(
      <>
        <BrandingPreview brand={baseBrand} />
        <SignInPreview brand={baseBrand} />
      </>,
    );
    expect(screen.queryByText('Status')).not.toBeInTheDocument();
  });

  it('caps FooterField at MAX_FOOTER_LINKS (6) and re-enables Add after removing one', () => {
    const sixLinks = Array.from({ length: 6 }, (_, i) => ({
      label: `Link ${i + 1}`,
      href: `/l/${i + 1}`,
    }));
    const p = props();
    render(<Manage {...p} branding={{ ...p.branding, footerLinks: sixLinks.slice(0, 5) }} />);

    const addBtn = () =>
      screen.getByRole('button', { name: keys.branding.manage.footer_links_add });
    expect(addBtn()).toBeEnabled();
    fireEvent.click(addBtn());
    fireEvent.change(screen.getByLabelText(keys.branding.manage.footer_link_label_label), {
      target: { value: 'Link 6' },
    });
    fireEvent.change(screen.getByLabelText(keys.branding.manage.footer_link_href_label), {
      target: { value: '/l/6' },
    });
    fireEvent.click(
      screen.getByRole('button', { name: keys.branding.manage.footer_link_add_confirm }),
    );

    expect(screen.getByText('Link 6 · /l/6')).toBeInTheDocument();
    expect(addBtn()).toBeDisabled();

    const removeButtons = screen.getAllByRole('button', {
      name: keys.branding.manage.remove_button,
    });
    fireEvent.click(removeButtons[0]);
    expect(addBtn()).toBeEnabled();
  });
});
