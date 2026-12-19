import type React from 'react';
import { BrandingBanner } from '../components/BrandingBanner';
import { BrandingHead } from '../components/BrandingHead';
import { BrandingMark } from '../components/BrandingMark';
import { Toaster } from '../components/ui/sonner';
import { usePageProps } from '../hooks/usePageProps';
import { BRAND_ACCENT, BRAND_DEFAULT_APP_NAME, BRAND_TECH } from '../lib/brand';

interface AuthCardShellProps {
  children: React.ReactNode;
  /**
   * `card` centres one glass card (forgot, verify, Keycloak). The two splits
   * put a column of context beside the form: `split-dark` is the brand pitch
   * on near-black (sign in), `split-light` an intro on the page surface
   * (register, accept invite). Both stack below `lg`; the dark split keeps
   * only its brand row above the form on small screens.
   */
  variant?: 'card' | 'split-dark' | 'split-light';
  /** Content of the split column. Ignored by the `card` variant. */
  aside?: React.ReactNode;
  /** Card width — `lg` for the longer forms (register, invite). */
  width?: 'md' | 'lg';
  /**
   * Tints the `card` variant's border — `destructive` for a dead link
   * (reset, invite), `warning` for one that still has a way out (resend
   * verification). Ignored by the split variants.
   */
  tone?: 'default' | 'destructive' | 'warning';
}

/**
 * Deck control sizing for the unauthenticated screens: 46px fields and 48px
 * primary buttons on a 10px radius, against the shadcn defaults of 36px and
 * 40px. Applied once to the card rather than spelled out on every field, so a
 * new auth screen cannot be born a size behind the six that exist. Both
 * heights clear the 44px phone tap target at every breakpoint — the fields
 * did not before, and the `size="lg"` buttons only did through a
 * `max-lg:min-h-11` override that is now redundant and gone.
 */
const DECK_CONTROLS = [
  '[&_[data-slot=input]]:h-[46px]',
  '[&_[data-slot=input]]:rounded-[10px]',
  '[&_[data-slot=button][data-size=lg]]:h-12',
  '[&_[data-slot=button][data-size=lg]]:rounded-[10px]',
].join(' ');

const CARD_BORDER_TONE: Record<NonNullable<AuthCardShellProps['tone']>, string> = {
  default: 'border-border',
  destructive: 'border-red-500/35',
  warning: 'border-amber-600/35',
};

/**
 * Full-viewport shell for unauthenticated flows
 * (login, register, password reset, email verify, invite accept).
 *
 * Light surface with emerald mesh blobs and a glass card — matches the
 * SimpleModulePython HiFi auth screens. Surfaces are semantic tokens rather
 * than literal whites, so the dark theme applies here too.
 */
export function AuthCardShell({
  children,
  variant = 'card',
  aside,
  width = 'md',
  tone = 'default',
}: AuthCardShellProps) {
  const { branding } = usePageProps();
  const appName = branding?.appName ?? BRAND_DEFAULT_APP_NAME;
  const logoUrl = branding?.logoUrl ?? null;
  const widthClass = width === 'lg' ? 'max-w-lg' : 'max-w-md';

  if (variant === 'card') {
    return (
      <>
        <main className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden bg-secondary/40 p-4">
          <BrandingHead />
          {/* Absolute so the banner spans the shell's full width without the
            centring flex column shrinking it to the card's width. */}
          <div className="absolute inset-x-0 top-0 z-10">
            <BrandingBanner />
          </div>
          <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
            <div className="absolute -top-[10%] -right-[10%] h-[600px] w-[600px] rounded-full bg-primary-600 opacity-15 blur-[100px]" />
            <div className="absolute -bottom-[10%] -left-[10%] h-[500px] w-[500px] rounded-full bg-primary-800 opacity-15 blur-[100px]" />
          </div>
          <div className={`relative w-full ${widthClass}`}>
            <div
              className={`rounded-3xl border ${CARD_BORDER_TONE[tone]} bg-card/85 p-7 shadow-xl backdrop-blur-xl backdrop-saturate-150 ${DECK_CONTROLS}`}
            >
              <div className="mb-5 flex items-center gap-2.5">
                <BrandingMark
                  appName={appName}
                  logoUrl={logoUrl}
                  accentColor={BRAND_ACCENT}
                  size="lg"
                  badgeClassName="shadow-md shadow-primary-600/30"
                  labelClassName="text-[17px] font-bold tracking-tight font-display text-foreground"
                  // The "python" tag belongs to the framework's own identity; a
                  // deployment that renamed the app shows only its own.
                  caption={appName === BRAND_DEFAULT_APP_NAME ? BRAND_TECH : undefined}
                />
              </div>
              {children}
            </div>
          </div>
        </main>
        <Toaster richColors position="bottom-right" />
      </>
    );
  }

  const dark = variant === 'split-dark';

  return (
    <>
      {/* The banner is a row of its own here rather than an overlay: the aside's
          lockup sits in the top-left corner of the dark column, exactly where an
          absolutely positioned banner would cover it. */}
      <main className="relative grid min-h-screen grid-cols-1 lg:grid-cols-[1.05fr_1fr] lg:grid-rows-[auto_1fr]">
        <BrandingHead />
        <div className="lg:col-span-2">
          <BrandingBanner />
        </div>
        <div
          className={
            dark
              ? 'relative flex flex-col overflow-hidden bg-landing-bg px-6 py-4 lg:px-12 lg:py-12'
              : // The light split needs two surfaces to read as a split at all.
                // Both columns were `bg-background`, so the seam was only the
                // card's 1px border; `bg-secondary/40` is the same page surface
                // the centred `card` variant sits on, and stays a token so the
                // dark theme still applies.
                'flex items-center bg-secondary/40 px-6 py-10 sm:px-12'
          }
        >
          {dark && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute -top-[10%] -left-[15%] h-[520px] w-[520px] rounded-full bg-primary-800 opacity-30 blur-[110px]"
            />
          )}
          <div className="relative flex w-full flex-1 flex-col">{aside}</div>
        </div>
        <div className="flex items-center justify-center bg-background px-4 py-10 sm:px-10">
          <div className={`w-full ${widthClass}`}>
            <div
              className={`rounded-2xl border border-border bg-card p-6 shadow-xl sm:p-8 ${DECK_CONTROLS}`}
            >
              {children}
            </div>
          </div>
        </div>
      </main>
      <Toaster richColors position="bottom-right" />
    </>
  );
}
