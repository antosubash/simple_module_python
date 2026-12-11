import { keys, useT } from '@simple-module-py/i18n';
import { FieldError } from '@simple-module-py/ui/components/ui/field';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import type { FieldErrors } from '@simple-module-py/ui/lib/api';
import { Lock, Mail } from 'lucide-react';
import { useId } from 'react';

interface Props {
  email: string;
  fullName: string;
  password: string;
  onEmailChange: (value: string) => void;
  onFullNameChange: (value: string) => void;
  onPasswordChange: (value: string) => void;
  /** Server validation messages keyed by field (422 or 400 with X-Error-Field). */
  fieldErrors?: FieldErrors;
}

export function CreateUserFields({
  email,
  fullName,
  password,
  onEmailChange,
  onFullNameChange,
  onPasswordChange,
  fieldErrors,
}: Props) {
  const { t } = useT();
  const emailErrorId = useId();
  const nameErrorId = useId();
  const passwordErrorId = useId();
  const emailError = fieldErrors?.email;
  const nameError = fieldErrors?.full_name;
  const passwordError = fieldErrors?.password;
  return (
    <>
      <div className="space-y-2">
        <Label htmlFor="email" className="text-sm font-medium text-muted-foreground">
          {t(keys.users.common.email)} <span className="text-destructive">*</span>
        </Label>
        <div className="relative">
          <Mail className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            id="email"
            type="email"
            value={email}
            onChange={(e) => onEmailChange(e.target.value)}
            placeholder={t(keys.users.create_fields.email_placeholder)}
            required
            autoComplete="off"
            className="pl-9"
            aria-invalid={!!emailError}
            aria-describedby={emailError ? emailErrorId : undefined}
          />
        </div>
        <FieldError id={emailErrorId} className="text-xs">
          {emailError}
        </FieldError>
      </div>

      <div className="space-y-2">
        <Label htmlFor="full_name" className="text-sm font-medium text-muted-foreground">
          {t(keys.users.create_fields.full_name_optional)}
        </Label>
        <Input
          id="full_name"
          type="text"
          value={fullName}
          onChange={(e) => onFullNameChange(e.target.value)}
          placeholder={t(keys.users.create_fields.name_placeholder)}
          maxLength={200}
          aria-invalid={!!nameError}
          aria-describedby={nameError ? nameErrorId : undefined}
        />
        <FieldError id={nameErrorId} className="text-xs">
          {nameError}
        </FieldError>
      </div>

      <div className="space-y-2">
        <Label htmlFor="password" className="text-sm font-medium text-muted-foreground">
          {t(keys.users.common.password)} <span className="text-destructive">*</span>
        </Label>
        <div className="relative">
          <Lock className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            id="password"
            type="password"
            value={password}
            onChange={(e) => onPasswordChange(e.target.value)}
            placeholder={t(keys.users.create_fields.password_placeholder)}
            required
            autoComplete="new-password"
            className="pl-9"
            aria-invalid={!!passwordError}
            aria-describedby={passwordError ? passwordErrorId : undefined}
          />
        </div>
        <FieldError id={passwordErrorId} className="text-xs">
          {passwordError}
        </FieldError>
        <p className="text-xs text-muted-foreground">{t(keys.users.create_fields.password_hint)}</p>
      </div>
    </>
  );
}
