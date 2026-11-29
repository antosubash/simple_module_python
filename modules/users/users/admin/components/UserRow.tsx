import { Link } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { TableCell, TableRow } from '@simple-module-py/ui/components/ui/table';
import { useRelativeTime } from '@simple-module-py/ui/hooks/use-relative-time';
import { initials } from '@simple-module-py/ui/lib/initials';
import { cn } from '@simple-module-py/ui/lib/utils';
import { LockedBadge, StatusPill } from './StatusPill';
import { UserRowMenu } from './UserRowMenu';
import type { UserListItem } from './user-list-item';
import type { UserRowActions } from './useUserRowActions';

/** Two-letter initials on a soft tile — emerald for an account in good standing. */
function Avatar({ user }: { user: UserListItem }) {
  if (user.state === 'invited') {
    // Nobody has accepted yet, so there is no name to abbreviate. A dashed
    // outline says "placeholder" without inventing letters.
    return (
      <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-dashed border-border text-xs text-muted-foreground">
        ✉
      </span>
    );
  }
  return (
    <span
      className={cn(
        'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[12px] font-bold',
        user.state === 'active'
          ? 'bg-primary-600/10 text-primary-700 dark:text-primary-400'
          : 'bg-secondary text-muted-foreground',
      )}
    >
      {initials(user.full_name, user.email ?? '')}
    </span>
  );
}

interface Props {
  user: UserListItem;
  actions: UserRowActions;
}

/**
 * One user, as a table row on `sm` and up.
 *
 * The member cell is a real `Link` stretched across the row rather than an
 * `onClick` on the `<tr>`: it gives the same big click target the deck draws,
 * but it is also focusable, reachable by keyboard, announced as a link, and
 * openable in a new tab. The cells after it sit above the overlay so the
 * kebab and Resend stay clickable.
 */
export function UserRow({ user, actions }: Props) {
  const { t } = useT();
  const { ago, until } = useRelativeTime();
  const emptyValue = t(keys.users.common.empty_value);
  const invited = user.state === 'invited';
  // Both member lines truncate, and this row is the only place a name or an
  // address is shown, so each carries its own rendered text in `title`:
  // arbitrary-length user data clips on real accounts long before seeded ones.
  // Each `title` sits on an element lifted above the link's row overlay (see
  // below) — under it, the overlay would answer the hover instead.
  const emailText = user.email ?? '';
  const primary = invited
    ? emailText || emptyValue
    : user.full_name || (emailText ? emailText.split('@')[0] : emptyValue);
  const secondary = invited
    ? t(keys.users.user_row.invited_meta, {
        ago: ago(user.invited_at),
        until: until(user.invite_expires_at),
      })
    : emailText || emptyValue;

  return (
    <TableRow
      className={cn(
        'group relative hover:bg-secondary/40',
        invited && 'bg-amber-500/5',
        // The deck dims the whole disabled row, not just its badge: the
        // account is out of service, and that reads at a glance.
        user.state === 'disabled' && 'opacity-60',
      )}
    >
      <TableCell className="py-3">
        <div className="flex items-center gap-3">
          <Avatar user={user} />
          <div className="min-w-0">
            {/* `before:` stretches this link over the whole row without
                nesting the other cells inside an anchor, which would swallow
                the kebab button and produce invalid markup. */}
            <Link
              href={`/admin/users/${user.id}`}
              className="truncate text-sm font-medium text-foreground before:absolute before:inset-0 before:content-[''] hover:underline focus-visible:underline focus-visible:outline-none"
            >
              {/* `relative` puts the text back on top of the link's own overlay
                  so it answers the hover: on the overlay the tooltip would
                  belong to the whole row and follow the pointer across every
                  other cell. Wrapping the text does not stop it truncating —
                  the anchor is still the element that clips. */}
              <span className="relative" title={primary}>
                {primary}
              </span>
            </Link>
            {/* Lifted for the same reason. The cost is that this one line stops
                being part of the row-wide click target; the rest of the row,
                including the name above it, still opens the user. */}
            <div
              title={secondary}
              className="relative truncate text-[12.5px] text-muted-foreground"
            >
              {secondary}
            </div>
          </div>
        </div>
      </TableCell>
      <TableCell className="hidden text-sm text-muted-foreground sm:table-cell">
        {user.roles.length > 0 ? user.roles.join(', ') : emptyValue}
      </TableCell>
      <TableCell className="hidden sm:table-cell">
        <div className="flex items-center gap-1.5">
          <StatusPill state={user.state} />
          {user.locked_until && <LockedBadge />}
          {user.is_external && (
            <Badge variant="outline" className="border-violet-200 bg-violet-50 text-violet-700">
              {t(keys.users.user_row.sso_badge)}
            </Badge>
          )}
        </div>
      </TableCell>
      <TableCell className="hidden text-sm text-muted-foreground lg:table-cell">
        {user.last_login_at ? ago(user.last_login_at) : emptyValue}
      </TableCell>
      {/* `relative` lifts the controls above the member link's overlay. */}
      <TableCell className="relative text-right whitespace-nowrap">
        {/* The deck puts "Resend" *in place of* the kebab on an invited row:
            nothing else in that menu applies to an account nobody has claimed
            yet, and the one thing you want is the one thing shown. Editing is
            still a row click away. */}
        {invited ? (
          <Button
            variant="ghost"
            size="sm"
            className="text-primary-700 hover:text-primary-800 max-lg:min-h-11 dark:text-primary-400"
            disabled={actions.busy === user.id}
            aria-label={t(keys.users.user_row.resend_aria, { email: user.email ?? '' })}
            onClick={() => actions.resendInvite(user.id, user.email ?? '')}
          >
            {t(keys.users.user_row.resend)}
          </Button>
        ) : (
          <UserRowMenu user={user} actions={actions} />
        )}
      </TableCell>
    </TableRow>
  );
}
