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
