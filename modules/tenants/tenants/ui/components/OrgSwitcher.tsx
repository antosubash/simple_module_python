import { keys, useT } from '@simple-module-py/i18n';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@simple-module-py/ui/components/ui/dropdown-menu';
import { confirmLeave, leaveApproved } from '@simple-module-py/ui/hooks/useLeaveGuard';
import { usePageProps } from '@simple-module-py/ui/hooks/usePageProps';
import { apiResult } from '@simple-module-py/ui/lib/api';
import { useHomeUrl } from '@simple-module-py/ui/lib/home-url';
import { Building2, ChevronsUpDown } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { api } from '../../pages/api.generated';
import { useTenantErrors } from '../hooks/useTenantErrors';

interface SwitcherProps {
  /** Only sent to signed-in users while the app is multi-tenant. */
  orgSwitcher?: { activeId: string | null; organisations: { id: string; name: string }[] };
}

interface Props {
  surface?: 'desktop' | 'mobile';
}

const TENANTS_URL = '/tenants/';

/**
 * The active organisation in the shell, with a switcher when the user belongs to several.
 * Reads its own `orgSwitcher` shared prop (already resolved for the request: no extra query),
 * which holds only the signed-in user's own organisations.
 */
export function OrgSwitcher({ surface = 'desktop' }: Props) {
  const { t } = useT();
  const { describe } = useTenantErrors();
  const { orgSwitcher } = usePageProps<SwitcherProps>();
  const homeUrl = useHomeUrl();
  const [switching, setSwitching] = useState(false);

  if (!orgSwitcher) return null;

  const mobile = surface === 'mobile';
  const nameClass = mobile ? 'max-w-24 truncate' : 'max-w-48 truncate';
  const { activeId, organisations } = orgSwitcher;
  const active = organisations.find((org) => org.id === activeId);

  if (organisations.length === 0) {
    return (
      <Button asChild variant="outline" size="sm" className="max-lg:min-h-11">
        <a href={TENANTS_URL} aria-label={t(keys.tenants.switcher.create_or_join)}>
          <Building2 className="size-4" aria-hidden="true" />
          <span className="whitespace-nowrap">{t(keys.tenants.switcher.create_or_join_short)}</span>
        </a>
      </Button>
    );
  }

  const label = t(keys.tenants.switcher.current, { name: active?.name ?? '' });
  if (organisations.length === 1 && active) {
    return (
      <span className="inline-flex items-center gap-2 text-sm font-medium" title={label}>
        <Building2 className="size-4 shrink-0" aria-hidden="true" />
        <span className={nameClass}>{active.name}</span>
      </span>
    );
  }

  async function handleSwitch(id: string) {
    if (id === active?.id || switching) return;
    // Before the request: a "Stay" after it would leave the old organisation's page
    // open while the server already works in the new one.
    if (!confirmLeave(t(keys.tenants.switcher.unsaved))) return;
    setSwitching(true);
    const result = await apiResult(
      api.POST('/api/tenants/{tenant_id}/switch', { params: { path: { tenant_id: id } } }),
    );
    if (!result.ok) {
      setSwitching(false);
      toast.error(describe(result, t(keys.tenants.index.toast_switch_failed)));
      return;
    }
    // Ready again if Back restores this page from the browser's back/forward cache.
    window.addEventListener('pagehide', () => setSwitching(false), { once: true });
    // Never stay: a detail page of the old organisation is a 404 in the new one. An app
    // without a signed-in home page has `/`, the public landing page, as its home.
    leaveApproved(homeUrl === '/' ? TENANTS_URL : homeUrl);
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          disabled={switching}
          aria-label={
            active
              ? t(keys.tenants.switcher.menu_label, { name: active.name })
              : t(keys.tenants.switcher.choose)
          }
          className="max-lg:min-h-11"
        >
          <Building2 className="size-4 shrink-0" aria-hidden="true" />
          <span className={nameClass}>{active?.name ?? t(keys.tenants.switcher.choose)}</span>
          <ChevronsUpDown className="size-3.5 shrink-0 opacity-60" aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        collisionPadding={8}
        className="min-w-56 max-w-[min(24rem,calc(100vw-1rem))]"
      >
        <DropdownMenuLabel>{t(keys.tenants.switcher.heading)}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={active?.id ?? ''} onValueChange={handleSwitch}>
          {organisations.map((org) => (
            <DropdownMenuRadioItem key={org.id} value={org.id} className="pointer-coarse:min-h-11">
              <span className="min-w-0 wrap-anywhere">{org.name}</span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild className="pointer-coarse:min-h-11">
          <a href={TENANTS_URL}>{t(keys.tenants.switcher.manage)}</a>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
