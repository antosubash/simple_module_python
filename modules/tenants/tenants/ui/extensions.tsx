import { type ExtensionRegistry, slots } from '@simple-module-py/ui/extensions';
import { OrgSwitcher } from './components/OrgSwitcher';

export function register(registry: ExtensionRegistry) {
  registry.registerSlot(slots.topbarActions, {
    id: 'tenants.org_switcher',
    order: -10,
    component: OrgSwitcher,
  });
}
