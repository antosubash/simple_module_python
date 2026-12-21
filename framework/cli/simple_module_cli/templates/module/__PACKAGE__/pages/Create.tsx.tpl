import { Head, useForm } from '@inertiajs/react';
import { useT } from '@simple-module-py/i18n';
import { keys } from './i18n.generated';
import { FormError } from '@simple-module-py/ui/components/FormError';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Field, FieldError, FieldLabel } from '@simple-module-py/ui/components/ui/field';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';

export default function Create() {
  const { t } = useT();
  const form = useForm({ name: '', description: '' });
  return (
    <PageShell title={t(keys.{{PACKAGE_NAME}}.create.title)}>
      <Head title={t(keys.{{PACKAGE_NAME}}.create.title)} />
      <form
        className="max-w-xl space-y-5"
        onSubmit={(e) => {
          e.preventDefault();
          form.post('/{{MODULE_SLUG}}/');
        }}
      >
        <FormError errors={form.errors} />
        <Field data-invalid={!!form.errors.name}>
          <FieldLabel htmlFor="name">{t(keys.{{PACKAGE_NAME}}.form.name_label)}</FieldLabel>
          <Input
            id="name"
            required
            value={form.data.name}
            onChange={(e) => form.setData('name', e.target.value)}
            aria-invalid={!!form.errors.name}
            aria-describedby={form.errors.name ? 'name-error' : undefined}
          />
          <FieldError id="name-error">{form.errors.name}</FieldError>
        </Field>
        <Field data-invalid={!!form.errors.description}>
          <FieldLabel htmlFor="description">{t(keys.{{PACKAGE_NAME}}.form.description_label)}</FieldLabel>
          <Textarea
            id="description"
            value={form.data.description}
            onChange={(e) => form.setData('description', e.target.value)}
            aria-invalid={!!form.errors.description}
            aria-describedby={form.errors.description ? 'description-error' : undefined}
          />
          <FieldError id="description-error">{form.errors.description}</FieldError>
        </Field>
        <Button type="submit" disabled={form.processing}>
          {t(keys.{{PACKAGE_NAME}}.create.submit_button)}
        </Button>
      </form>
    </PageShell>
  );
}

Create.layout = [AuthenticatedLayout];
