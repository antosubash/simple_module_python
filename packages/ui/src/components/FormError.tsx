import { cn } from '../lib/utils';
import { stripValueErrorPrefix } from '../lib/validation-messages';

/**
 * The validation error that belongs to no single field, such as one from a
 * Pydantic `model_validator`. The server sends it as `errors.general`, which no
 * per-field slot renders: put `<FormError errors={form.errors} />` in every form.
 */
export function FormError({
  errors,
  className,
}: {
  errors: Partial<Record<string, string>>;
  className?: string;
}) {
  const message = errors.general && stripValueErrorPrefix(errors.general);
  if (!message) return null;
  return (
    <p role="alert" className={cn('text-sm text-destructive', className)}>
      {message}
    </p>
  );
}
