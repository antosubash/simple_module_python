import { Head, Link, router } from '@inertiajs/react';
import { useT } from '@simple-module-py/i18n';
import { Inbox, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { keys } from './i18n.generated';
import { ConfirmActionDialog } from '@simple-module-py/ui/components/ConfirmActionDialog';
import { EmptyState } from '@simple-module-py/ui/components/EmptyState';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { useApiErrorToast } from '@simple-module-py/ui/hooks/use-api-error-toast';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { apiResult } from '@simple-module-py/ui/lib/api';
import { api, type components } from './api.generated';

/** The API's DTO, generated from `{{SINGULAR_CLASS}}Out` — the view sends the same shape. */
type Item = components['schemas']['{{SINGULAR_CLASS}}Out'];

export default function Browse({ items }: { items: Item[] }) {
  const { t } = useT();
  const showError = useApiErrorToast(keys.{{PACKAGE_NAME}}.browse.delete_failed);
  const [deleting, setDeleting] = useState<Item | null>(null);
  const editLabel = t(keys.{{PACKAGE_NAME}}.browse.edit_link);

  async function remove(item: Item) {
    const result = await apiResult(
      api.DELETE('/api/{{MODULE_SLUG}}/{item_id}', { params: { path: { item_id: item.id } } }),
    );
    showError(result);
    if (result.ok) router.reload({ only: ['items'] });
  }

  return (
    <PageShell
      title={t(keys.{{PACKAGE_NAME}}.browse.title)}
      description={t(keys.{{PACKAGE_NAME}}.browse.description)}
    >
      <Head title={t(keys.{{PACKAGE_NAME}}.browse.title)} />
      <div className="mb-4 flex justify-end">
        <Button asChild>
          <Link href="/{{MODULE_SLUG}}/create">{t(keys.{{PACKAGE_NAME}}.browse.new_button)}</Link>
        </Button>
      </div>
      {items.length === 0 ? (
        <EmptyState
          icon={Inbox}
          title={t(keys.{{PACKAGE_NAME}}.browse.empty_title)}
          description={t(keys.{{PACKAGE_NAME}}.browse.empty_description)}
        />
      ) : (
        <ul className="divide-y">
          {items.map((item) => (
            <li key={item.id} className="flex items-center justify-between gap-4 py-2">
              <span className="min-w-0 break-words">{item.name}</span>
              <span className="flex shrink-0 gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link href={`/{{MODULE_SLUG}}/${item.id}/edit`}>{editLabel}</Link>
                </Button>
                <Button variant="outline" size="sm" onClick={() => setDeleting(item)}>
                  {t(keys.{{PACKAGE_NAME}}.browse.delete_button)}
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <ConfirmActionDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        icon={Trash2}
        title={t(keys.{{PACKAGE_NAME}}.browse.delete_title, { name: deleting?.name ?? '' })}
        description={t(keys.{{PACKAGE_NAME}}.browse.delete_description)}
        confirmLabel={t(keys.{{PACKAGE_NAME}}.browse.delete_button)}
        cancelLabel={t(keys.{{PACKAGE_NAME}}.browse.cancel_button)}
        onConfirm={() => deleting && remove(deleting)}
      />
    </PageShell>
  );
}

Browse.layout = [AuthenticatedLayout];
