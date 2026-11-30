import { keys, useT } from '@simple-module-py/i18n';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';

/** Mirrors `MAX_LOGIN_HEADING_LEN` and `MAX_LOGIN_TAGLINE_LEN` in `branding/core/constants.py`. */
const MAX_LOGIN_HEADING = 120;
const MAX_LOGIN_TAGLINE = 300;

interface LoginCopyFieldProps {
  heading: string;
  tagline: string;
  onHeadingChange: (value: string) => void;
  onTaglineChange: (value: string) => void;
  disabled: boolean;
}

/**
 * Optional heading and tagline shown in the login page's split-aside column.
 * Blank fields fall back to the users module's default copy.
 */
export function LoginCopyField({
  heading,
  tagline,
  onHeadingChange,
  onTaglineChange,
  disabled,
}: LoginCopyFieldProps) {
  const { t } = useT();

  return (
    <div className="flex flex-col gap-2.5">
      <span className="text-[12.5px] font-medium text-muted-foreground">
        {t(keys.branding.manage.login_copy_label)}
      </span>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="login_heading" className="text-[12px] text-muted-foreground">
            {t(keys.branding.manage.login_heading_label)}
          </Label>
          <Input
            id="login_heading"
            value={heading}
            maxLength={MAX_LOGIN_HEADING}
            disabled={disabled}
            placeholder={t(keys.branding.manage.login_heading_placeholder)}
            onChange={(e) => onHeadingChange(e.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="login_tagline" className="text-[12px] text-muted-foreground">
            {t(keys.branding.manage.login_tagline_label)}
          </Label>
          <Input
            id="login_tagline"
            value={tagline}
            maxLength={MAX_LOGIN_TAGLINE}
            disabled={disabled}
            placeholder={t(keys.branding.manage.login_tagline_placeholder)}
            onChange={(e) => onTaglineChange(e.target.value)}
          />
        </div>
      </div>
    </div>
  );
}
