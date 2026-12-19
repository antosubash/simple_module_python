import { Head, router } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { PaginationBar } from '@simple-module-py/ui/components/PaginationBar';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Card } from '@simple-module-py/ui/components/ui/card';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { Download, X } from 'lucide-react';
import { useState } from 'react';
import { BrowseEmpty } from '../ui/components/BrowseEmpty';
import { CorrelationBanner } from '../ui/components/Correlation';
import { type AuditEntryRead, EntriesTable } from '../ui/components/EntriesTable';
import {
  ALL,
  type AppliedFilters,
  type EntityTypeOption,
  FilterBar,
  type FilterState,
} from '../ui/components/FilterBar';

interface Props {
  items: AuditEntryRead[];
  total: number;
  page: number;
  page_size: number;
  entity_types: EntityTypeOption[];
  tenant_ids: string[];
  multi_tenant?: boolean;
  platform_tenant_value: string;
  /** Where the CSV lives; the current filters are appended to it. */
  export_url: string;
  target_user_label?: string | null;
  /** `correlation_id` is set only by the per-row "Related" pivot — it has no
   * control in FilterBar. */
  filters: AppliedFilters;
}

const CLEARED: FilterState = {
  entityType: ALL,
  action: ALL,
  tenantId: ALL,
  userId: '',
  targetUserId: '',
  fromDate: '',
  toDate: '',
};

/** The screen's filters as a query string — shared by navigation and the
 * export link, so a CSV can never disagree with the table above it. */
function queryFor(
  next: FilterState,
  correlationId: string | null,
  page: number,
  pageSize: number,
): URLSearchParams {
  const p: Record<string, string> = {};
  if (next.entityType && next.entityType !== ALL) p.entity_type = next.entityType;
  if (next.action && next.action !== ALL) p.action = next.action;
  if (next.tenantId && next.tenantId !== ALL) p.tenant_id = next.tenantId;
  if (next.userId) p.user_id = next.userId;
  if (next.targetUserId) p.target_user_id = next.targetUserId;
  if (correlationId) p.correlation_id = correlationId;
  if (next.fromDate) p.from_date = next.fromDate;
  if (next.toDate) p.to_date = next.toDate;
  if (page > 1) p.page = String(page);
  if (pageSize !== 50) p.page_size = String(pageSize);
  return new URLSearchParams(p);
}

function Browse({
  items,
  total,
  page,
  page_size,
  entity_types,
  tenant_ids,
  multi_tenant = true,
  platform_tenant_value,
  export_url,
  target_user_label,
  filters,
}: Props) {
  const { t } = useT();

  const [state, setState] = useState<FilterState>({
    entityType: filters.entity_type ?? ALL,
    action: filters.action ?? ALL,
    tenantId: filters.tenant_id ?? ALL,
    userId: filters.user_id ?? '',
    targetUserId: filters.target_user_id ?? '',
    fromDate: filters.from_date ?? '',
    toDate: filters.to_date ?? '',
  });

  // Correlation rides alongside the FilterState rather than inside it: there is
  // no control for it in FilterBar, so it survives an Apply and is dropped only
  // when something asks for it to be.
  function navigate(next: FilterState, nextPage = 1, correlationId = filters.correlation_id) {
    const query = queryFor(next, correlationId, nextPage, page_size);
    // Trailing slash: the browse route is registered at "/" under
    // VIEW_PREFIX and reaches the app via `include_router`, which
    // `_clone_bare_prefix_route` cannot alias — the bare form costs a 307
    // on every filter change. Matches MENU_URL in constants.py.
    router.visit(`/admin/audit-log/?${query.toString()}`);
  }

  function handleClear() {
    setState(CLEARED);
    navigate(CLEARED, 1, null);
  }

  // Pivoting to an action drops the other filters on purpose — the question
  // being asked is "what else did this request touch", and answering it through
  // a filter that already excluded some of those rows would answer it wrongly.
  function handleCorrelationSelect(id: string) {
    setState(CLEARED);
    navigate(CLEARED, 1, id);
  }

  // The applied filters, not the unsubmitted form state: the button must
  // export what the table is showing.
  const exportHref = `${export_url}?${queryFor(
    {
      entityType: filters.entity_type ?? ALL,
      action: filters.action ?? ALL,
      tenantId: filters.tenant_id ?? ALL,
      userId: filters.user_id ?? '',
      targetUserId: filters.target_user_id ?? '',
      fromDate: filters.from_date ?? '',
      toDate: filters.to_date ?? '',
    },
    filters.correlation_id,
    1,
    page_size,
  ).toString()}`;

  return (
    <>
      <Head title={t(keys.audit_log.browse.title)} />
      <PageShell
        title={t(keys.audit_log.browse.title)}
        description={t(keys.audit_log.browse.description)}
        actions={
          <Button asChild variant="outline" className="gap-1.5 max-lg:min-h-11">
            <a href={exportHref} download>
              <Download className="size-4" aria-hidden="true" />
              {t(keys.audit_log.browse.export_csv)}
            </a>
          </Button>
        }
      >
        <FilterBar
          state={state}
          entity_types={entity_types}
          tenant_ids={tenant_ids}
          multi_tenant={multi_tenant}
          platform_tenant_value={platform_tenant_value}
          onChange={setState}
          onSubmit={() => navigate(state)}
          onClear={handleClear}
        />

        {filters.target_user_id && (
          <Button
            variant="outline"
            size="sm"
            className="mb-4 gap-2 rounded-full"
            aria-label={t(keys.audit_log.filters.clear_target_user)}
            onClick={() => {
              const next = { ...state, targetUserId: '' };
              setState(next);
              navigate(next);
            }}
          >
            {t(keys.audit_log.filters.target_user_label)}:{' '}
            {target_user_label || filters.target_user_id}
            <X className="size-3" aria-hidden="true" />
          </Button>
        )}

        {filters.correlation_id && total > 0 && (
          <CorrelationBanner count={total} onClear={handleClear} />
        )}

        <Card className="border-border overflow-hidden p-0">
          {items.length === 0 ? (
            <BrowseEmpty
              applied={filters}
              entityTypes={entity_types}
              platformTenantValue={platform_tenant_value}
              targetUserLabel={target_user_label}
              onClear={handleClear}
            />
          ) : (
            <EntriesTable
              items={items}
              multi_tenant={multi_tenant}
              correlationId={filters.correlation_id}
              onCorrelationSelect={handleCorrelationSelect}
            />
          )}

          <PaginationBar
            page={page}
            perPage={page_size}
            total={total}
            onPageChange={(next) => navigate(state, next)}
          />
        </Card>
      </PageShell>
    </>
  );
}

Browse.layout = [AdminLayout];
export default Browse;
