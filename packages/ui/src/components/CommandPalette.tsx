import { router } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { defaultFilter } from 'cmdk';
import { Search } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flattenMenu } from '../lib/menu';
import { isPostMenuItem, type MenuItem } from '../types';
import { NavIcon } from './NavIcon';
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from './ui/command';

interface CommandPaletteProps {
  /** Sidebar entries, already filtered to what this user may see. */
  navItems: MenuItem[];
  /** Profile / log out / anything else the user menu offers. */
  accountItems: MenuItem[];
}

/**
 * ⌘K over everything the sidebar can reach.
 *
 * Built from the same menu registry the sidebar renders, so it inherits the
 * permission filtering already applied to those entries and cannot offer a
 * destination the user would be 403'd from. Account actions come last: it is
 * the keyboard route to log out, which otherwise lives only behind the avatar
 * dropdown.
 */
export function CommandPalette({ navItems, accountItems }: CommandPaletteProps) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const returnFocus = useRef<HTMLElement | null>(null);

  const changeOpen = useCallback((nextOpen: boolean) => {
    if (nextOpen) {
      setSearch('');
      returnFocus.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
    }
    setOpen(nextOpen);
  }, []);

  useEffect(
    () => () => {
      returnFocus.current = null;
    },
    [],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // Exactly Ctrl/Cmd+K: modules bind Shift/Alt variants (the chat drawer uses Ctrl/Cmd+Shift+K, #1385).
      if (e.key.toLowerCase() === 'k' && (e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        changeOpen(!open);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, changeOpen]);

  const go = (item: MenuItem) => {
    // Navigation owns focus on the destination, even when this layout stays mounted.
    returnFocus.current = null;
    setOpen(false);
    if (isPostMenuItem(item)) router.post(item.url);
    else router.visit(item.url);
  };

  const navigationGroupLabel = t(keys.ui.nav_groups.navigation);
  const accountGroupLabel = t(keys.ui.nav_groups.account);

  const groups = useMemo(() => {
    const bucketed: Record<string, MenuItem[]> = {};
    for (const parent of navItems) {
      for (const item of flattenMenu([parent])) {
        const key = item.group || parent.group || navigationGroupLabel;
        if (!bucketed[key]) bucketed[key] = [];
        bucketed[key].push(item);
      }
    }
    // Account actions render through the same loop as every other group —
    // folded in last so they keep sorting after Navigation, matching where
    // "log out" otherwise lives, behind the avatar dropdown. Merged rather
    // than assigned: a nav item whose own `group` happens to translate to
    // the same label as "Account" must not silently vanish from the palette.
    if (accountItems.length > 0) {
      bucketed[accountGroupLabel] = [
        ...(bucketed[accountGroupLabel] ?? []),
        ...flattenMenu(accountItems),
      ];
    }
    return bucketed;
  }, [navItems, accountItems, navigationGroupLabel, accountGroupLabel]);

  const filter = (_value: string, search: string, keywords?: string[]) => {
    const query = search.trim().toLowerCase();
    const [group = '', label = ''] = keywords?.map((word) => word.toLowerCase()) ?? [];
    const wordPrefix = (text: string) => text.startsWith(query) || text.includes(` ${query}`);
    if (!query || label === query) return 1;
    if (wordPrefix(label)) return 0.9;
    if (wordPrefix(group)) return 0.8;
    // A group query must not admit unrelated fuzzy subsequences from other groups.
    if (
      Object.keys(groups).some((name) => wordPrefix(name.toLowerCase())) &&
      !label.includes(query)
    )
      return 0;
    return defaultFilter(label, query) * 0.7;
  };
  // cmdk sorts items within groups; order groups by their best label match too.
  const rankedGroups = Object.entries(groups).sort(
    ([a, aItems], [b, bItems]) =>
      Math.max(...bItems.map((item) => filter('', search, [b, item.label]))) -
      Math.max(...aItems.map((item) => filter('', search, [a, item.label]))),
  );

  return (
    <>
      <button
        type="button"
        onClick={() => changeOpen(true)}
        className="flex items-center gap-2 rounded-lg border border-border px-2.5 py-1.5 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground max-lg:min-h-11 pointer-coarse:min-h-11"
      >
        <Search className="size-3.5" aria-hidden="true" />
        <span>{t(keys.ui.command_palette.trigger)}</span>
        <kbd className="ml-1 font-mono text-[10px] max-lg:text-xs tracking-wide opacity-70">⌘K</kbd>
      </button>

      <CommandDialog
        filter={filter}
        open={open}
        onOpenChange={changeOpen}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (returnFocus.current?.isConnected) returnFocus.current.focus();
          returnFocus.current = null;
        }}
        title={t(keys.ui.command_palette.title)}
        description={t(keys.ui.command_palette.description)}
      >
        <CommandInput
          value={search}
          onValueChange={setSearch}
          placeholder={t(keys.ui.command_palette.placeholder)}
        />
        <CommandList>
          <CommandEmpty>{t(keys.ui.command_palette.empty)}</CommandEmpty>
          {rankedGroups.map(([group, items]) => (
            <CommandGroup key={group} heading={group}>
              {items.map((item) => (
                <CommandItem
                  key={item.key || item.url}
                  value={`${group} ${item.label} ${item.key || item.url}`}
                  keywords={[group, item.label]}
                  onSelect={() => go(item)}
                >
                  <NavIcon name={item.icon} />
                  {item.label}
                </CommandItem>
              ))}
            </CommandGroup>
          ))}
        </CommandList>
      </CommandDialog>
    </>
  );
}
