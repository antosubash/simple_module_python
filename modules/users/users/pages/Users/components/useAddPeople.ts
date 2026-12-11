import { router } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { apiResult, type FieldErrors, NETWORK_FAILURE } from '@simple-module-py/ui/lib/api';
import type React from 'react';
import { useRef, useState } from 'react';
import { toast } from 'sonner';
import { api } from '../../api.generated';
import { isPlausibleEmail } from '../invite-emails';
import type { InviteResult } from './InviteResults';

export type Mode = 'invite' | 'create';

/** Create-mode inputs that can carry a server field error from `POST /api/users/admin`. */
const CREATE_FIELDS = ['email', 'full_name', 'password'] as const;
type CreateField = (typeof CREATE_FIELDS)[number];

const USERS_INDEX = '/admin/users/';

function initialMode(): Mode {
  if (typeof window === 'undefined') return 'invite';
  return new URLSearchParams(window.location.search).get('mode') === 'create' ? 'create' : 'invite';
}

/** State and submit flow for both modes of the Add people screen. */
export function useAddPeople() {
  const { t } = useT();

  const [mode, setMode] = useState<Mode>(initialMode);
  const [selectedRoles, setSelectedRoles] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<InviteResult[]>([]);
  const [retrying, setRetrying] = useState<string | null>(null);

  // Invite mode
  const [emails, setEmails] = useState<string[]>([]);
  const [message, setMessage] = useState('');
  // Create mode
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const createValues = { email, full_name: fullName, password };
  const createValuesRef = useRef(createValues);
  createValuesRef.current = createValues;
  const createModeVersion = useRef(0);

  /** Editing a field clears the server's complaint about it (#1383). */
  const clearFieldError = (field: CreateField) =>
    setFieldErrors((prev) => {
      if (!(field in prev)) return prev;
      const { [field]: _cleared, ...rest } = prev;
      return rest;
    });

  const toggleRole = (roleName: string) =>
    setSelectedRoles((prev) =>
      prev.includes(roleName) ? prev.filter((r) => r !== roleName) : [...prev, roleName],
    );

  // Invalid chips are excluded rather than blocking: one typo in a pasted
  // column must not hold up the other nineteen addresses.
  const validEmails = emails.filter(isPlausibleEmail);

  /** A failed result as the form's error line; the network case reads "try again". */
  const failWith = (res: { status: number; detail: string | null }, fallback: string) =>
    setError(
      res.status === NETWORK_FAILURE
        ? t(keys.users.common.error_try_again)
        : (res.detail ?? fallback),
    );

  async function postInvites(addresses: string[]): Promise<InviteResult[] | null> {
    const res = await apiResult(
      api.POST('/api/users/admin/invite/bulk', {
        body: { emails: addresses, role_names: selectedRoles, message: message.trim() || null },
      }),
    );
    if (!res.ok) {
      failWith(res, t(keys.users.add_people.error_invite_failed));
      return null;
    }
    return (res.data?.results as InviteResult[] | undefined) ?? [];
  }

  async function submitInvite() {
    const next = await postInvites(validEmails);
    if (next === null) return;
    setResults(next);
    const sent = next.filter((r) => r.status === 'sent').length;
    if (sent > 0) toast.success(t(keys.users.add_people.toast_invites_sent, { count: sent }));
    // Only clear the box when nothing needs following up — otherwise the
    // admin loses the list they still have to act on.
    if (next.every((r) => r.status !== 'failed')) {
      setEmails([]);
      setMessage('');
    }
  }

  /** Re-post one address, replacing just its row in the last batch. */
  async function retry(address: string) {
    setRetrying(address);
    setError(null);
    try {
      const next = await postInvites([address]);
      if (next === null || next.length === 0) return;
      setResults((prev) => prev.map((row) => (row.email === address ? next[0] : row)));
    } finally {
      setRetrying(null);
    }
  }

  async function submitCreate() {
    const submittedModeVersion = createModeVersion.current;
    const res = await apiResult(
      api.POST('/api/users/admin', {
        body: { email, password, full_name: fullName || null, role_names: selectedRoles },
      }),
    );
    if (!res.ok) {
      // Leaving create mode discards validation, even if the admin switches back before it arrives.
      if (submittedModeVersion !== createModeVersion.current) return;
      const serverFieldErrors: FieldErrors = { ...res.fieldErrors };
      const errorField = res.status === 400 ? res.headers.get('X-Error-Field') : null;
      if (
        errorField &&
        res.detail &&
        !serverFieldErrors[errorField] &&
        Object.hasOwn(createValues, errorField)
      ) {
        serverFieldErrors[errorField] = res.detail;
      }
      // Keep server messages beside the values that were validated (#1383, #1390).
      const next: FieldErrors = {};
      for (const field of CREATE_FIELDS) {
        if (serverFieldErrors[field] && createValuesRef.current[field] === createValues[field]) {
          next[field] = serverFieldErrors[field];
        }
      }
      setFieldErrors(next);
      const hasFieldError = CREATE_FIELDS.some((field) => serverFieldErrors[field]);
      const hasOtherError = Object.keys(serverFieldErrors).some(
        (field) => !Object.hasOwn(createValues, field),
      );
      if (!hasFieldError || hasOtherError)
        failWith(res, t(keys.users.add_people.error_create_failed));
      return;
    }
    toast.success(t(keys.users.add_people.toast_user_created));
    router.visit(USERS_INDEX);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setFieldErrors({});
    setLoading(true);
    try {
      await (mode === 'invite' ? submitInvite() : submitCreate());
    } finally {
      setLoading(false);
    }
  }

  const canSubmit =
    mode === 'invite' ? validEmails.length > 0 : email.trim() !== '' && password !== '';

  const submitLabel = loading
    ? t(keys.users.add_people.submitting)
    : mode === 'invite'
      ? t(keys.users.add_people.submit_invite, { count: validEmails.length })
      : t(keys.users.add_people.submit_create);

  return {
    mode,
    changeMode: (next: Mode) => {
      createModeVersion.current += 1;
      setMode(next);
      setError(null);
      setFieldErrors({});
    },
    selectedRoles,
    toggleRole,
    error,
    loading,
    results,
    retrying,
    retry,
    emails,
    setEmails,
    message,
    setMessage,
    email,
    setEmail: (value: string) => {
      setEmail(value);
      clearFieldError('email');
    },
    fullName,
    setFullName: (value: string) => {
      setFullName(value);
      clearFieldError('full_name');
    },
    password,
    setPassword: (value: string) => {
      setPassword(value);
      clearFieldError('password');
    },
    fieldErrors,
    canSubmit,
    submitLabel,
    handleSubmit,
  };
}
