import { Head } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { InlineBanner } from '@simple-module-py/ui/components/InlineBanner';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { usePermissions } from '@simple-module-py/ui/hooks/use-permissions';
import { apiResult } from '@simple-module-py/ui/lib/api';
import { Building2, Plus } from 'lucide-react';
import { useState } from 'react';
import { CreatedTokenDialog } from '../ui/components/CreatedTokenDialog';
import { CreateTokenDialog } from '../ui/components/CreateTokenDialog';
import { RevokeTokenDialog } from '../ui/components/RevokeTokenDialog';
import { TokenPagination } from '../ui/components/TokenPagination';
import { TokenTable } from '../ui/components/TokenTable';
import { useTokenActions } from '../ui/components/useTokenActions';
import type { CreatePayload, TokenFormProps } from '../ui/types';
import { api } from './api.generated';

interface Props extends TokenFormProps {
  roles: string[];
  tenant_required: boolean;
}

/** Every token in the active tenant; service keys are created here. */
function Admin(props: Props) {
  const { t } = useT();
  const { can } = usePermissions();
  const [creating, setCreating] = useState(false);
  // An audit-log link lands here as ?token=<id>; mark that row.
  const highlightId =
    typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('token');
  const actions = useTokenActions({
    create: (body) => apiResult(api.POST('/api/api_tokens/admin/service-keys', { body })),
    revoke: (id) =>
      apiResult(
        api.POST('/api/api_tokens/admin/tokens/{token_id}/revoke', {
          params: { path: { token_id: id } },
        }),
      ),
  });

  async function submit(payload: CreatePayload) {
    const ok = await actions.create(payload);
    if (ok) setCreating(false);
    return ok;
  }

  return (
    <>
      <Head title={t(keys.api_tokens.admin.title)} />
      <PageShell
        title={t(keys.api_tokens.admin.title)}
        description={t(keys.api_tokens.admin.description)}
        actions={
          <Button onClick={() => setCreating(true)} disabled={props.tenant_required}>
            <Plus className="size-4" />
            {t(keys.api_tokens.admin.new_service_key)}
          </Button>
        }
      >
        {props.tenant_required ? (
          <InlineBanner
            icon={Building2}
            tone="warning"
            title={t(keys.api_tokens.admin.tenant_required)}
            description={t(keys.api_tokens.admin.tenant_required_description)}
            action={
              can('tenants.platform.view') && (
                <Button asChild variant="outline" size="sm">
                  <a href="/admin/tenants/">{t(keys.api_tokens.admin.open_tenants)}</a>
                </Button>
              )
            }
          />
        ) : (
          <TokenTable
            tokens={props.tokens}
            showOwner
            highlightId={highlightId}
            onRevoke={actions.setPendingRevoke}
          />
        )}
        {!props.tenant_required && <TokenPagination {...props.pagination} />}
      </PageShell>

      <CreateTokenDialog
        open={creating}
        onOpenChange={setCreating}
        variant="service"
        scopes={props.scopes}
        scopeGroups={props.scope_groups}
        roles={props.roles}
        expiryPresets={props.expiry_presets}
        busy={actions.busy}
        onSubmit={submit}
      />
      <CreatedTokenDialog token={actions.created} onClose={actions.clearCreated} />
      <RevokeTokenDialog
        token={actions.pendingRevoke}
        busy={actions.busy}
        onCancel={() => actions.setPendingRevoke(null)}
        onConfirm={actions.confirmRevoke}
      />
    </>
  );
}

export default Admin;
