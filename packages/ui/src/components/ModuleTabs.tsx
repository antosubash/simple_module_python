import { Link, usePage } from '@inertiajs/react';
import type { ReactElement } from 'react';
import { findActiveItem } from '../lib/menu';
import { isPostMenuItem } from '../types';
import { Tabs, TabsList, TabsTrigger } from './ui/tabs';

export function ModuleTabs({
  section = 'sidebar',
}: {
  section?: 'sidebar' | 'adminSidebar';
}): ReactElement | null {
  const page = usePage();
  const items = page.props.menus?.[section] ?? [];
  const active = findActiveItem(items, page.url);
  if (!active) return null;
  const parent = items.find(
    (item) => item.children?.length && (item === active || item.children.includes(active)),
  );
  if (!parent) return null;

  return (
    <Tabs value={active.key || active.url} activationMode="manual">
      <TabsList aria-label={parent.label} className="max-w-full overflow-x-auto max-lg:h-auto">
        {[parent, ...(parent.children ?? [])].map((item) => (
          <TabsTrigger
            key={item.key || item.url}
            value={item.key || item.url}
            asChild
            className="max-lg:min-h-11 pointer-coarse:min-h-11"
            onKeyDown={(event) => {
              if (event.key === ' ' && !isPostMenuItem(item)) {
                event.preventDefault();
                event.currentTarget.click();
              }
            }}
          >
            <Link
              href={item.url}
              method={isPostMenuItem(item) ? 'post' : 'get'}
              as={isPostMenuItem(item) ? 'button' : 'a'}
            >
              {item.label}
            </Link>
          </TabsTrigger>
        ))}
      </TabsList>
    </Tabs>
  );
}
