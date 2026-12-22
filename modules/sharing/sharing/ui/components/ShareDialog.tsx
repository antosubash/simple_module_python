import { keys, type TranslationKey, useT } from '@simple-module-py/i18n';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@simple-module-py/ui/components/ui/dialog';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { NativeSelect } from '@simple-module-py/ui/components/ui/native-select';
import { Fragment, isValidElement, type ReactNode, useId, useRef, useState } from 'react';
import { MIN_QUERY, useShares } from '../hooks/useShares';

export interface ShareRole {
  value: string;
  label: string;
}
export interface ShareDialogProps {
  resourceType: string;
  resourceId: string;
  /**
   * Human name of the resource ("Pilot project"). Used in the dialog title and
   * description and in the default trigger's accessible name, so several Share
   * buttons on one page are told apart.
   */
  resourceLabel?: string;
  /** Translated labels for the resource's custom share_roles. Defaults to view/edit. */
  roles?: readonly ShareRole[];
  /**
   * Controlled open state. When omitted, the dialog manages its own open state.
   * Keep a given instance either controlled or uncontrolled for its lifetime.
   */
  open?: boolean;
  /** Called when the dialog requests an open-state change. */
  onOpenChange?: (open: boolean) => void;
  /**
   * Custom trigger rendered inside `<DialogTrigger>`.
   * - `undefined`: renders the default Share button.
   * - `null` (or `false`): omits `<DialogTrigger>` entirely (restoring focus to the invoking control on close).
   * - Interactive element (`<button>`, `<a>`, or a keyboard-operable component forwarding props/refs): slotted via `asChild`.
   * - Plain text or non-interactive element (e.g. `<span>`): wrapped in a native `<DialogTrigger type="button">`.
   */
  trigger?: ReactNode | null;
}

function isSlottableTrigger(node: ReactNode): boolean {
  if (!isValidElement(node) || node.type === Fragment) return false;
  return (
    typeof node.type === 'function' ||
    typeof node.type === 'object' ||
    node.type === 'button' ||
    node.type === 'a'
  );
}

export function ShareDialog(props: ShareDialogProps) {
  // A different resource gets a fresh dialog, including its selected role.
  return <ResourceShareDialog key={`${props.resourceType}/${props.resourceId}`} {...props} />;
}

function ResourceShareDialog({
  resourceType,
  resourceId,
  resourceLabel,
  roles,
  open: controlledOpen,
  onOpenChange,
  trigger,
}: ShareDialogProps) {
  const { t } = useT();
  const id = useId();
  const options = roles ?? [
    { value: 'view', label: t(keys.sharing.dialog.role_view) },
    { value: 'edit', label: t(keys.sharing.dialog.role_edit) },
  ];
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false);
  const isControlled = controlledOpen !== undefined;
  const open = isControlled ? controlledOpen : uncontrolledOpen;
  const triggerOmitted = trigger === null || trigger === false;
  const prevOpenRef = useRef(false);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  if (open && !prevOpenRef.current && triggerOmitted) {
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    returnFocusRef.current = active instanceof HTMLElement ? active : null;
  }
  prevOpenRef.current = open;
  const [selected, setSelected] = useState(options[0]?.value ?? '');
  const role = options.some((option) => option.value === selected) ? selected : options[0]?.value;
  const state = useShares(resourceType, resourceId, open);
  const subjectLabel = (type: string, subjectId: string, fallback: string) => {
    if (type !== 'tenant_role') return fallback;
    const labels: Record<string, string> = {
      owner: t(keys.sharing.subjects.owner),
      admin: t(keys.sharing.subjects.admin),
      member: t(keys.sharing.subjects.member),
    };
    return labels[subjectId] ?? fallback;
  };
  const handleOpenChange = (next: boolean) => {
    if (state.pending) return;
    if (!isControlled) setUncontrolledOpen(next);
    onOpenChange?.(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      {triggerOmitted ? null : trigger === undefined ? (
        <DialogTrigger asChild>
          <Button
            type="button"
            variant="outline"
            aria-label={
              resourceLabel ? t(keys.sharing.dialog.button_for, { name: resourceLabel }) : undefined
            }
          >
            {t(keys.sharing.dialog.button)}
          </Button>
        </DialogTrigger>
      ) : isSlottableTrigger(trigger) ? (
        <DialogTrigger asChild>{trigger}</DialogTrigger>
      ) : (
        <DialogTrigger type="button">{trigger}</DialogTrigger>
      )}
      <DialogContent
        className="max-h-[85vh] overflow-y-auto"
        showCloseButton={false}
        onCloseAutoFocus={
          triggerOmitted
            ? (event) => {
                const target = returnFocusRef.current;
                returnFocusRef.current = null;
                if (target?.isConnected) {
                  event.preventDefault();
                  target.focus();
                }
              }
            : undefined
        }
      >
        <DialogHeader>
          <DialogTitle>
            {resourceLabel
              ? t(keys.sharing.dialog.title_for, { name: resourceLabel })
              : t(keys.sharing.dialog.title)}
          </DialogTitle>
          <DialogDescription>
            {resourceLabel
              ? t(keys.sharing.dialog.description_for, { name: resourceLabel })
              : t(keys.sharing.dialog.description)}
          </DialogDescription>
        </DialogHeader>
        <section className="space-y-2" aria-label={t(keys.sharing.dialog.current)}>
          <h3 className="text-sm font-medium">{t(keys.sharing.dialog.current)}</h3>
          {state.loading ? (
            <p role="status">{t(keys.sharing.dialog.loading)}</p>
          ) : state.shares.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t(keys.sharing.dialog.none)}</p>
          ) : (
            <ul className="divide-y rounded-md border">
              {state.shares.map((share) => {
                const name = subjectLabel(
                  share.subject_type,
                  share.subject_id,
                  share.subject_label ?? share.subject_id,
                );
                return (
                  <li
                    key={share.id}
                    className="flex items-center justify-between gap-2 px-3 py-2 text-sm"
                  >
                    <div className="min-w-0 break-words">
                      <p>{name}</p>
                      <p className="text-muted-foreground">
                        {options.find((option) => option.value === share.role)?.label ?? share.role}
                      </p>
                      {share.expired && <p>{t(keys.sharing.list.expired)}</p>}
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={state.pending}
                      aria-label={t(keys.sharing.dialog.revoke_for, { name })}
                      onClick={() => void state.revoke(share)}
                    >
                      {t(keys.sharing.dialog.revoke)}
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <section className="space-y-3">
          {state.subjectTypes.length > 1 && (
            <div className="grid gap-2">
              <Label htmlFor={`${id}-subject-type`}>{t(keys.sharing.dialog.subject_type)}</Label>
              <NativeSelect
                id={`${id}-subject-type`}
                value={state.subjectType}
                disabled={state.pending}
                onChange={(event) => state.setSubjectType(event.target.value)}
              >
                {state.subjectTypes.map((provider) => (
                  <option key={provider.subject_type} value={provider.subject_type}>
                    {t(provider.label_key as TranslationKey)}
                  </option>
                ))}
              </NativeSelect>
            </div>
          )}
          <div className="grid gap-2">
            <Label htmlFor={`${id}-search`}>{t(keys.sharing.dialog.search_label)}</Label>
            <Input
              id={`${id}-search`}
              type="search"
              value={state.query}
              placeholder={t(keys.sharing.dialog.search_placeholder)}
              onChange={(event) => state.setQuery(event.target.value)}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor={`${id}-role`}>{t(keys.sharing.dialog.role)}</Label>
            <NativeSelect
              id={`${id}-role`}
              value={role ?? ''}
              disabled={!options.length}
              onChange={(event) => setSelected(event.target.value)}
            >
              {options.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div aria-live="polite">
            {state.tooShort ? (
              <p className="text-sm text-muted-foreground">
                {t(keys.sharing.dialog.search_min, { min: MIN_QUERY })}
              </p>
            ) : state.searching ? (
              <p>{t(keys.sharing.dialog.loading)}</p>
            ) : state.candidates.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                {t(keys.sharing.dialog.no_candidates)}
              </p>
            ) : (
              <ul className="max-h-48 divide-y overflow-auto rounded-md border">
                {state.candidates.map((candidate) => (
                  <li
                    key={candidate.id}
                    className="flex items-center justify-between gap-2 px-3 py-2 text-sm"
                  >
                    <div className="min-w-0 break-words">
                      <p>
                        {subjectLabel(candidate.subject_type, candidate.id, candidate.display_name)}
                      </p>
                      <p className="text-xs text-muted-foreground">{candidate.email}</p>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      disabled={state.pending || state.loading || !role}
                      onClick={() => role && void state.grant(candidate, role)}
                    >
                      {t(keys.sharing.dialog.grant)}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
        {state.error && (
          <p className="text-sm text-destructive" role="alert">
            {state.error}
          </p>
        )}
        <DialogClose asChild>
          <Button type="button" variant="outline" disabled={state.pending}>
            {t(keys.sharing.dialog.close)}
          </Button>
        </DialogClose>
      </DialogContent>
    </Dialog>
  );
}
