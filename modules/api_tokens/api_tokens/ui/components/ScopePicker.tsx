import { Checkbox } from '@simple-module-py/ui/components/ui/checkbox';
import { Label } from '@simple-module-py/ui/components/ui/label';
import type { ScopeGroup } from '../types';

interface Props {
  idPrefix: string;
  groups: ScopeGroup[];
  selected: string[];
  onChange: (next: string[]) => void;
}

/** Token scopes grouped like the permission catalogue, each with its label and raw key. */
export function ScopePicker({ idPrefix, groups, selected, onChange }: Props) {
  const toggle = (key: string, on: boolean) =>
    onChange(on ? [...selected, key] : selected.filter((v) => v !== key));
  return (
    <div className="max-h-64 space-y-4 overflow-y-auto rounded-md border p-3">
      {groups.map((group) => (
        <fieldset key={group.name} className="space-y-2">
          {group.label && <legend className="text-sm font-semibold">{group.label}</legend>}
          {group.scopes.map((scope) => {
            const id = `${idPrefix}-${scope.key}`;
            return (
              <div key={scope.key} className="flex items-start gap-2">
                <Checkbox
                  id={id}
                  className="mt-0.5"
                  checked={selected.includes(scope.key)}
                  onCheckedChange={(on) => toggle(scope.key, on === true)}
                />
                <Label htmlFor={id} className="flex flex-col items-start gap-0 font-normal">
                  {scope.label ? (
                    <>
                      <span className="text-sm">{scope.label}</span>
                      <span className="font-mono text-xs text-muted-foreground">{scope.key}</span>
                    </>
                  ) : (
                    <span className="font-mono text-xs">{scope.key}</span>
                  )}
                </Label>
              </div>
            );
          })}
        </fieldset>
      ))}
    </div>
  );
}
