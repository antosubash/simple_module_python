import type { MenuItem } from '../types';
import { isUnder, trimmed } from './current-path';

export function flattenMenu(items: MenuItem[]): MenuItem[] {
  return items.flatMap((item) => [item, ...flattenMenu(item.children ?? [])]);
}

/** Longest matching path wins, including entries nested below a parent. */
export function findActiveItem(items: MenuItem[], url: string): MenuItem | null {
  let best: MenuItem | null = null;
  for (const item of flattenMenu(items)) {
    if (!isUnder(url, item.url)) continue;
    const length = trimmed(item.url).length;
    // A permission-filtered container can point at its first visible child.
    if (
      !best ||
      length > trimmed(best.url).length ||
      (length === trimmed(best.url).length && best.children?.includes(item))
    )
      best = item;
  }
  return best;
}

/**
 * Resolve a positive integer badge count from Inertia page props using a
 * dotted path (e.g. `"notifications.unreadCount"` or `"unreadCount"`).
 * Returns `null` for missing paths, non-integers, or values `<= 0`.
 */
export function resolveMenuBadgeCount(
  props: Record<string, unknown>,
  badgeProp: string | undefined,
): number | null {
  if (!badgeProp) return null;
  let current: unknown = props;
  for (const segment of badgeProp.split('.')) {
    if (!segment || typeof current !== 'object' || current === null || Array.isArray(current)) {
      return null;
    }
    if (!Object.hasOwn(current, segment)) return null;
    current = (current as Record<string, unknown>)[segment];
  }
  if (typeof current !== 'number' || !Number.isInteger(current) || current <= 0) {
    return null;
  }
  return current;
}

export function formatBadgeCount(count: number): string {
  return count > 99 ? '99+' : String(count);
}
