import { keys, useT } from '@simple-module-py/i18n';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { type ApiResult, apiFetch } from '@simple-module-py/ui/lib/api';
import { useEffect, useRef, useState } from 'react';

/** One input of a step's form — `SetupField` on the server. */
export interface StepField {
  name: string;
  label: string;
  type: string;
  required: boolean;
  autocomplete: string;
  minLength: number | null;
}

/** `SetupAction` on the server, minus the handler. Labels arrive translated. */
export interface StepAction {
  /** Combined forms describe the follow-up step while the checklist keeps both steps. */
  title?: string;
  description?: string;
  submitLabel: string;
  fields: StepField[];
}

/**
 * Turn a FastAPI error body into one line of text.
 *
 * `detail` is a string for `HTTPException`, but an array of
 * `{loc, msg, ...}` objects for a 422 — which is exactly what a short password
 * or a malformed address produces. Interpolating that array straight into an
 * Error yields "[object Object]", the one form of the message that tells the
 * operator nothing.
 */
export function errorMessage(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown })?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => (typeof item === 'string' ? item : (item as { msg?: string })?.msg))
      .filter(Boolean);
    if (parts.length > 0) return parts.join('; ');
  }
  return fallback;
}

function splitErrors(
  result: Pick<ApiResult<unknown>, 'status' | 'error'>,
  fieldNames: Set<string>,
  fallback: string,
): { fieldErrors: Record<string, string>; formError: string | null } {
  const bodyDetail = (result.error as { detail?: unknown } | null)?.detail;
  if (result.status === 422 && Array.isArray(bodyDetail)) {
    const mappedFields: Record<string, string> = {};
    const formParts: string[] = [];
    for (const item of bodyDetail as { loc?: unknown[]; msg?: unknown }[]) {
      const msg = typeof item === 'string' ? item : item?.msg;
      if (typeof msg !== 'string' || !msg.trim()) continue;
      const locField = item?.loc?.[item.loc.length - 1];
      const fieldKey = locField !== undefined ? String(locField) : null;
      if (fieldKey && fieldNames.has(fieldKey)) {
        mappedFields[fieldKey] = msg;
      } else {
        formParts.push(msg);
      }
    }
    const hasFieldErrors = Object.keys(mappedFields).length > 0;
    return {
      fieldErrors: mappedFields,
      formError: formParts.length > 0 ? formParts.join('; ') : hasFieldErrors ? null : fallback,
    };
  }

  return {
    fieldErrors: {},
    formError: errorMessage(result.error, fallback),
  };
}

/**
 * Completes one setup step through the action its module registered.
 *
 * On success the browser goes to `/` rather than reloading the wizard: if this
 * was the last required step every /setup route now 404s, and if it was not,
 * the gate sends the browser straight back here.
 */
export function StepForm({
  stepId,
  action,
  csrfToken,
  initialError,
}: {
  stepId: string;
  action: StepAction;
  csrfToken: string;
  initialError?: string;
}) {
  const { t } = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(initialError ?? null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [done, setDone] = useState(false);
  const focusFirstError = useRef(false);

  useEffect(() => {
    if (!focusFirstError.current) return;
    focusFirstError.current = false;
    const firstInvalid = action.fields.find((f) => Object.hasOwn(fieldErrors, f.name));
    if (firstInvalid) {
      document.getElementById(`setup-${stepId}-${firstInvalid.name}`)?.focus();
    }
  }, [fieldErrors, action.fields, stepId]);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setFieldErrors({});

    const form = new FormData(event.currentTarget);
    const data: Record<string, string | null> = {};
    for (const field of action.fields) {
      const value = form.get(field.name);
      // An empty optional field is "not given", not an empty string.
      data[field.name] = typeof value === 'string' && value !== '' ? value : null;
    }

    // `/setup/*` is outside the OpenAPI document and its token is the page
    // prop, not the session one, so it is passed explicitly (`apiFetch` leaves
    // a header the caller set alone). `apiFetch` sends Accept: application/json,
    // which matters: the host renders an Inertia error *page* for a 4xx unless
    // the caller prefers JSON, and the operator would never see why.
    const result = await apiFetch(`/setup/steps/${encodeURIComponent(stepId)}`, {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrfToken },
      json: data,
    });
    if (!result.ok) {
      const fieldNames = new Set(action.fields.map((f) => f.name));
      const split = splitErrors(result, fieldNames, t(keys.hosting.setup.request_failed));
      focusFirstError.current = Object.keys(split.fieldErrors).length > 0;
      setFieldErrors(split.fieldErrors);
      setError(split.formError);
    } else {
      setDone(true);
      const body = result.data as { redirect?: string } | undefined;
      window.location.href = body?.redirect === '/setup' ? '/setup' : '/';
    }
    setBusy(false);
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      {action.fields.map((field) => {
        const id = `setup-${stepId}-${field.name}`;
        const fieldErr = Object.hasOwn(fieldErrors, field.name)
          ? fieldErrors[field.name]
          : undefined;
        const errorId = `${id}-error`;
        return (
          <div key={field.name} className="space-y-1.5">
            <Label htmlFor={id}>{field.label}</Label>
            <Input
              id={id}
              name={field.name}
              type={field.type}
              disabled={busy}
              required={field.required}
              minLength={field.minLength ?? undefined}
              autoComplete={field.autocomplete || undefined}
              aria-invalid={Boolean(fieldErr)}
              aria-describedby={fieldErr ? errorId : undefined}
              onChange={() => {
                if (fieldErr) {
                  setFieldErrors((prev) => {
                    const next = { ...prev };
                    delete next[field.name];
                    return next;
                  });
                }
              }}
            />
            {fieldErr && (
              <p id={errorId} className="text-sm text-destructive">
                {fieldErr}
              </p>
            )}
          </div>
        );
      })}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {done && <p className="text-sm text-primary-700">{t(keys.hosting.setup.done)}</p>}

      <Button type="submit" disabled={busy}>
        {busy ? t(keys.hosting.setup.working) : action.submitLabel}
      </Button>
    </form>
  );
}
