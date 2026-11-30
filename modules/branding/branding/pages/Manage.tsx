import { Head, router } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Card, CardContent } from '@simple-module-py/ui/components/ui/card';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { type ApiResult, apiFetch, apiResult } from '@simple-module-py/ui/lib/api';
import type { SharedProps } from '@simple-module-py/ui/types';
import { useMemo, useState } from 'react';
import { toast } from 'sonner';
import { BannerField, type BannerSeverity } from '../ui/components/BannerField';
import { ColorField } from '../ui/components/ColorField';
import { DesignPackField, type DesignPackOption } from '../ui/components/DesignPackField';
import { type BrandingForm, countBrandingChanges } from '../ui/components/dirty';
import { FooterField } from '../ui/components/FooterField';
import { isValidColor, normalizeHex } from '../ui/components/hex';
import { ImageDropzones, type ImageKind } from '../ui/components/ImageDropzones';
import { LoginCopyField } from '../ui/components/LoginCopyField';
import { PresetField, type PresetOption } from '../ui/components/PresetField';
import { PreviewTabs } from '../ui/components/PreviewTabs';
import { api } from './api.generated';

/** Matches `BUILTIN_PRESETS[0]` in `branding/presets.py`. */
const DEFAULT_SWATCH = '#0f766e';
/** Mirrors `DEFAULT_APP_NAME` in `branding/settings.py`. */
const DEFAULT_APP_NAME = 'SimpleModule';
/** Mirrors `MAX_APP_NAME_LEN` in `branding/constants.py`. */
const MAX_APP_NAME = 60;
/** Matches Python `str.strip()` whitespace (includes U+001C–U+001F & U+0085, excludes U+FEFF). */
const PY_WHITESPACE_CODES = new Set([
  0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x1f, 0x20, 0x85, 0xa0, 0x1680, 0x2000, 0x2001,
  0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x2028, 0x2029, 0x202f,
  0x205f, 0x3000,
]);
const isPyBlank = (s: string) =>
  [...s].every((ch) => PY_WHITESPACE_CODES.has(ch.codePointAt(0) ?? -1));

// ``designPacks`` and ``presets`` are page props, not shared ones: the
// choices depend on which modules the host has installed, so only the view
// can supply them.
type ManageProps = SharedProps & {
  designPacks?: DesignPackOption[];
  presets?: PresetOption[];
};

function Manage(page: ManageProps) {
  const { t } = useT();
  const { auth, branding } = page;
  const canManage = auth?.permissions?.includes('branding.manage');

  // What the server currently holds. Recomputed whenever an Inertia visit
  // brings fresh props, which is how the dirty count falls back to zero after
  // a successful publish without any explicit reset.
  const baseline = useMemo<BrandingForm>(
    () => ({
      appName: branding?.appName ?? '',
      color: branding?.primaryColor ?? '',
      designPack: branding?.designPack ?? '',
      bannerMessage: branding?.banner?.message ?? '',
      bannerSeverity: (branding?.banner?.severity as BannerSeverity) ?? 'info',
      footerText: branding?.footerText ?? '',
      footerLinks: branding?.footerLinks ?? [],
      loginHeading: branding?.loginHeading ?? '',
      loginTagline: branding?.loginTagline ?? '',
    }),
    [branding],
  );

  const [form, setForm] = useState<BrandingForm>(baseline);
  const [busy, setBusy] = useState(false);
  const changes = countBrandingChanges(form, baseline);
  const locked = !canManage || busy;
  const appNameValid = !isPyBlank(form.appName);
  const colorValid = isValidColor(form.color);
  const accent = normalizeHex(form.color) ?? DEFAULT_SWATCH;

  const set = (patch: Partial<BrandingForm>) => setForm((current) => ({ ...current, ...patch }));

  async function run<T>(
    work: () => Promise<ApiResult<T>>,
    errorMsg: string,
    onSuccess?: (data: T) => void,
  ) {
    setBusy(true);
    const result = await work();
    setBusy(false);
    if (!result.ok) {
      toast.error(result.detail ? `${errorMsg}: ${result.detail}` : errorMsg);
      return;
    }
    onSuccess?.(result.data);
    toast.success(t(keys.branding.manage.saved_toast));
    router.reload();
  }

  const publish = () =>
    run(
      () =>
        apiResult(
          api.PUT('/api/branding/', {
            body: {
              app_name: form.appName,
              primary_color: normalizeHex(form.color) ?? '',
              design_pack: form.designPack,
              banner_message: form.bannerMessage,
              banner_severity: form.bannerSeverity,
              footer_text: form.footerText,
              footer_links: form.footerLinks,
              login_heading: form.loginHeading,
              login_tagline: form.loginTagline,
            },
          }),
        ),
      t(keys.branding.manage.error_toast),
      (saved) => {
        if (!saved) return;
        setForm((current) => ({
          ...current,
          appName: saved.app_name ?? current.appName,
          color: saved.primary_color ?? current.color,
          designPack: saved.design_pack ?? current.designPack,
          bannerMessage: saved.banner_message ?? current.bannerMessage,
          bannerSeverity: (saved.banner_severity as BannerSeverity) ?? current.bannerSeverity,
          footerText: saved.footer_text ?? current.footerText,
          footerLinks: saved.footer_links ?? current.footerLinks,
          loginHeading: saved.login_heading ?? current.loginHeading,
          loginTagline: saved.login_tagline ?? current.loginTagline,
        }));
      },
    );

  // The image routes take the kind as a path segment and the upload is
  // multipart, so they go through the untyped twin.
  const uploadImage = (kind: ImageKind, file: File) => {
    const body = new FormData();
    body.append('file', file);
    return run(
      () => apiFetch(`/api/branding/${kind}`, { method: 'POST', body }),
      t(keys.branding.manage.upload_error_toast),
    );
  };

  const removeImage = (kind: ImageKind) =>
    run(
      () => apiFetch(`/api/branding/${kind}`, { method: 'DELETE' }),
      t(keys.branding.manage.error_toast),
    );

  return (
    <>
      <Head title={t(keys.branding.manage.title)} />
      <PageShell
        title={t(keys.branding.manage.title)}
        description={t(keys.branding.manage.description)}
        actions={
          <>
            {changes > 0 && (
              <span className="text-[13px] text-amber-700">
                {t(keys.branding.manage.unsaved_changes, { count: changes })}
              </span>
            )}
            <Button
              variant="outline"
              size="sm"
              className="max-lg:min-h-11"
              disabled={locked || changes === 0}
              onClick={() => setForm(baseline)}
            >
              {t(keys.branding.manage.discard)}
            </Button>
            {/* Nothing staged, nothing to publish: images upload on pick, so
                with a zero change count this button would PUT the values the
                server already holds and report success for doing nothing. */}
            <Button
              size="sm"
              className="max-lg:min-h-11"
              disabled={locked || changes === 0 || !colorValid || !appNameValid}
              onClick={publish}
            >
              {busy ? t(keys.branding.manage.publishing) : t(keys.branding.manage.publish)}
            </Button>
          </>
        }
      >
        <div className="grid gap-4 lg:grid-cols-[1.15fr_1fr]">
          <Card className="border-border">
            <CardContent className="flex flex-col gap-4 pt-5">
              <div className="grid gap-3.5 sm:grid-cols-2">
                <div className="flex flex-col gap-2">
                  <Label
                    htmlFor="app_name"
                    className="text-[12.5px] font-medium text-muted-foreground"
                  >
                    {t(keys.branding.manage.app_name_label)}
                  </Label>
                  <Input
                    id="app_name"
                    value={form.appName}
                    maxLength={MAX_APP_NAME}
                    disabled={locked}
                    aria-invalid={!appNameValid}
                    aria-describedby={appNameValid ? undefined : 'app_name_error'}
                    onChange={(e) => set({ appName: e.target.value })}
                  />
                  {appNameValid ? null : (
                    <p id="app_name_error" role="alert" className="text-xs text-destructive">
                      {t(keys.branding.manage.app_name_required)}
                    </p>
                  )}
                </div>
                <ColorField
                  value={form.color}
                  fallback={DEFAULT_SWATCH}
                  disabled={locked}
                  onChange={(color) => set({ color })}
                />
              </div>

              {/* The *effective* colour, not the stored one: with nothing set
                  the site already renders emerald, and a preset row where no
                  chip is active claims the opposite. */}
              <PresetField
                options={page.presets ?? []}
                activeColor={accent}
                onSelect={(swatch) => set({ color: swatch })}
                disabled={locked}
              />

              <BannerField
                message={form.bannerMessage}
                severity={form.bannerSeverity}
                onMessageChange={(bannerMessage) => set({ bannerMessage })}
                onSeverityChange={(bannerSeverity) => set({ bannerSeverity })}
                disabled={locked}
              />

              <ImageDropzones
                logoUrl={branding?.logoUrl ?? null}
                logoDarkUrl={branding?.logoDarkUrl ?? null}
                faviconUrl={branding?.faviconUrl ?? null}
                onUpload={uploadImage}
                onRemove={removeImage}
                disabled={locked}
              />

              <FooterField
                text={form.footerText}
                onTextChange={(footerText) => set({ footerText })}
                links={form.footerLinks}
                onChange={(footerLinks) => set({ footerLinks })}
                disabled={locked}
              />

              <LoginCopyField
                heading={form.loginHeading}
                tagline={form.loginTagline}
                onHeadingChange={(loginHeading) => set({ loginHeading })}
                onTaglineChange={(loginTagline) => set({ loginTagline })}
                disabled={locked}
              />

              <div className="mt-auto flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3.5">
                <span className="text-[12.5px] text-muted-foreground">
                  {t(keys.branding.manage.publish_note)}
                </span>
                <DesignPackField
                  options={page.designPacks ?? []}
                  value={form.designPack}
                  onChange={(designPack) => set({ designPack })}
                  disabled={locked}
                />
              </div>
            </CardContent>
          </Card>

          <PreviewTabs
            brand={{
              appName: form.appName || DEFAULT_APP_NAME,
              accent,
              logoUrl: branding?.logoUrl ?? null,
              logoDarkUrl: branding?.logoDarkUrl ?? null,
              bannerMessage: form.bannerMessage,
              footerText: form.footerText,
              footerLinks: form.footerLinks,
              menuLabels: (page.menus?.sidebar ?? []).map((item) => item.label),
            }}
          />
        </div>
      </PageShell>
    </>
  );
}

Manage.layout = [AdminLayout];

export default Manage;
