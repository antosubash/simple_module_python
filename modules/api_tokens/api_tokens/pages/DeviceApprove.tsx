import { Head, Link, router } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Alert, AlertDescription, AlertTitle } from '@simple-module-py/ui/components/ui/alert';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@simple-module-py/ui/components/ui/card';
import { Checkbox } from '@simple-module-py/ui/components/ui/checkbox';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { NativeSelect, NativeSelectOption } from '@simple-module-py/ui/components/ui/native-select';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { currentCsrfToken } from '@simple-module-py/ui/lib/csrf-token';
import { AlertCircle, CheckCircle2, ShieldAlert, Terminal } from 'lucide-react';
import { type FormEvent, useId, useState } from 'react';

interface DeviceRequestInfo {
  id: string;
  user_code: string;
  client_name: string;
  hostname: string;
  tenant_hint: string | null;
  expires_at: string;
}

interface DeviceApproveProps {
  code: string;
  request_info: DeviceRequestInfo | null;
  lookup_error: string | null;
  server_origin: string;
  tenants: Array<{ id: string; slug: string; name: string; role: string }>;
  selected_tenant_id: string | null;
  multi_tenant: boolean;
  scopes: string[];
  default_expiry_days: number;
  max_lifetime_days: number;
  expiry_presets: number[];
  outcome: 'approved' | 'denied' | null;
  token_name: string | null;
}

function toggleScope(list: string[], value: string, checked: boolean): string[] {
  return checked ? [...list, value] : list.filter((item) => item !== value);
}

function DeviceApprove(props: DeviceApproveProps) {
  const { t } = useT();
  const id = useId();
  const [codeInput, setCodeInput] = useState(props.code);
  const [tenantId, setTenantId] = useState(props.selected_tenant_id ?? '');
  const [chosenScopes, setChosenScopes] = useState<string[]>(props.scopes);
  const [expiryDays, setExpiryDays] = useState<number>(props.default_expiry_days);
  const [busy, setBusy] = useState(false);

  function handleLookup(event: FormEvent) {
    event.preventDefault();
    const trimmed = codeInput.trim();
    if (!trimmed) return;
    router.get('/api-tokens/device', { code: trimmed }, { preserveState: false });
  }

  function handleApprove(event: FormEvent) {
    event.preventDefault();
    if (!props.request_info || busy) return;
    setBusy(true);
    router.post(
      '/api-tokens/device/approve',
      {
        user_code: props.request_info.user_code,
        request_id: props.request_info.id,
        tenant_id: tenantId || null,
        scopes: chosenScopes,
        expires_in_days: expiryDays,
      },
      {
        headers: { 'X-CSRF-Token': currentCsrfToken() ?? '' },
        onFinish: () => setBusy(false),
      },
    );
  }

  function handleDeny() {
    if (!props.request_info || busy) return;
    setBusy(true);
    router.post(
      '/api-tokens/device/deny',
      {
        user_code: props.request_info.user_code,
        request_id: props.request_info.id,
      },
      {
        headers: { 'X-CSRF-Token': currentCsrfToken() ?? '' },
        onFinish: () => setBusy(false),
      },
    );
  }

  const missingTenant = props.multi_tenant && !tenantId;
  const canApprove =
    Boolean(props.request_info) && chosenScopes.length > 0 && !missingTenant && !busy;

  return (
    <>
      <Head title={t(keys.api_tokens.device.title)} />
      <PageShell
        title={t(keys.api_tokens.device.title)}
        description={t(keys.api_tokens.device.description)}
      >
        <div className="mx-auto max-w-xl space-y-6">
          {props.outcome === 'approved' && (
            <Alert>
              <CheckCircle2 className="size-4" />
              <AlertTitle>{t(keys.api_tokens.device.approved_title)}</AlertTitle>
              <AlertDescription className="space-y-3">
                <p>
                  {t(keys.api_tokens.device.approved_description, {
                    name: props.token_name ?? '',
                  })}
                </p>
                <Button variant="outline" size="sm" asChild>
                  <Link href="/api-tokens/">{t(keys.api_tokens.device.manage_tokens)}</Link>
                </Button>
              </AlertDescription>
            </Alert>
          )}

          {props.outcome === 'denied' && (
            <Alert variant="destructive">
              <ShieldAlert className="size-4" />
              <AlertTitle>{t(keys.api_tokens.device.denied_title)}</AlertTitle>
              <AlertDescription>{t(keys.api_tokens.device.denied_description)}</AlertDescription>
            </Alert>
          )}

          {props.outcome === null && !props.request_info && (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Terminal className="size-5" />
                  {t(keys.api_tokens.device.code_label)}
                </CardTitle>
                <CardDescription>{t(keys.api_tokens.device.description)}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {props.lookup_error && (
                  <Alert variant="destructive">
                    <AlertCircle className="size-4" />
                    <AlertDescription>{props.lookup_error}</AlertDescription>
                  </Alert>
                )}
                <form onSubmit={handleLookup} className="flex gap-2">
                  <Input
                    id={`${id}-code`}
                    value={codeInput}
                    maxLength={16}
                    placeholder={t(keys.api_tokens.device.code_placeholder)}
                    onChange={(e) => setCodeInput(e.target.value.toUpperCase())}
                    className="font-mono tracking-widest uppercase"
                    required
                  />
                  <Button type="submit" disabled={!codeInput.trim()}>
                    {t(keys.api_tokens.device.continue)}
                  </Button>
                </form>
              </CardContent>
            </Card>
          )}

          {props.outcome === null && props.request_info && (
            <Card>
              <CardHeader>
                <CardTitle>{t(keys.api_tokens.device.confirm_heading)}</CardTitle>
                <div className="mt-3 rounded-md border bg-muted/50 py-3 text-center font-mono text-2xl font-semibold tracking-[0.25em]">
                  {props.request_info.user_code}
                </div>
              </CardHeader>
              <CardContent>
                <form onSubmit={handleApprove} className="space-y-5">
                  <dl className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-md border p-3 text-sm">
                    <dt className="text-muted-foreground">{t(keys.api_tokens.device.client)}</dt>
                    <dd className="font-mono">{props.request_info.client_name}</dd>
                    <dt className="text-muted-foreground">{t(keys.api_tokens.device.hostname)}</dt>
                    <dd className="font-mono">{props.request_info.hostname}</dd>
                    <dt className="text-muted-foreground">{t(keys.api_tokens.device.server)}</dt>
                    <dd className="truncate font-mono">{props.server_origin}</dd>
                  </dl>

                  {props.multi_tenant && (
                    <div className="space-y-2">
                      <Label htmlFor={`${id}-tenant`}>{t(keys.api_tokens.device.tenant)}</Label>
                      {props.tenants.length > 0 ? (
                        <NativeSelect
                          id={`${id}-tenant`}
                          value={tenantId}
                          onChange={(e) => setTenantId(e.target.value)}
                        >
                          {props.tenants.map((tenant) => (
                            <NativeSelectOption key={tenant.id} value={tenant.id}>
                              {tenant.name} ({tenant.slug})
                            </NativeSelectOption>
                          ))}
                        </NativeSelect>
                      ) : (
                        <Alert variant="destructive">
                          <AlertCircle className="size-4" />
                          <AlertDescription>
                            {t(keys.api_tokens.device.no_tenants)}
                          </AlertDescription>
                        </Alert>
                      )}
                    </div>
                  )}

                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <Label>{t(keys.api_tokens.form.scopes)}</Label>
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => setChosenScopes(props.scopes)}
                        >
                          {t(keys.api_tokens.device.scopes_select_all)}
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => setChosenScopes([])}
                        >
                          {t(keys.api_tokens.device.scopes_clear)}
                        </Button>
                      </div>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {t(keys.api_tokens.form.scopes_hint)}
                    </p>
                    <div className="max-h-48 space-y-2 overflow-y-auto rounded-md border p-3">
                      {props.scopes.map((scope) => {
                        const cbId = `${id}-scope-${scope}`;
                        return (
                          <div key={scope} className="flex items-center gap-2">
                            <Checkbox
                              id={cbId}
                              checked={chosenScopes.includes(scope)}
                              onCheckedChange={(on) =>
                                setChosenScopes(toggleScope(chosenScopes, scope, on === true))
                              }
                            />
                            <Label htmlFor={cbId} className="font-mono text-xs font-normal">
                              {scope}
                            </Label>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor={`${id}-expiry`}>{t(keys.api_tokens.form.expiry)}</Label>
                    <NativeSelect
                      id={`${id}-expiry`}
                      value={String(expiryDays)}
                      onChange={(e) => setExpiryDays(Number(e.target.value))}
                    >
                      {props.expiry_presets.map((preset) => (
                        <NativeSelectOption key={preset} value={String(preset)}>
                          {t(keys.api_tokens.form.days, { count: preset })}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </div>

                  <div className="flex justify-end gap-2 pt-2">
                    <Button type="button" variant="outline" disabled={busy} onClick={handleDeny}>
                      {t(keys.api_tokens.device.deny)}
                    </Button>
                    <Button type="submit" disabled={!canApprove}>
                      {t(keys.api_tokens.device.approve)}
                    </Button>
                  </div>
                </form>
              </CardContent>
            </Card>
          )}
        </div>
      </PageShell>
    </>
  );
}

DeviceApprove.layout = [AuthenticatedLayout];
export default DeviceApprove;
