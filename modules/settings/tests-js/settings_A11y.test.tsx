import { configureI18n } from '@simple-module-py/i18n';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import Browse from '../settings/pages/Browse';
import ModulesEdit from '../settings/pages/ModulesEdit';
import { FieldSource } from '../settings/ui/components/FieldSource';

vi.mock('@inertiajs/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@inertiajs/react')>()),
  Head: () => null,
  Link: ({ children, ...props }: React.ComponentProps<'a'>) => <a {...props}>{children}</a>,
  usePage: () => ({ url: '/admin/settings/', props: { menus: {}, auth: { user: null } } }),
  router: { on: () => () => {}, replace: vi.fn(), reload: vi.fn() },
}));

beforeEach(() => {
  configureI18n({
    locale: 'en',
    messages: {
      'ui.nav.sidebar': 'Section navigation',
      'ui.nav.footer': 'Footer links',
      'ui.nav.breadcrumb': 'Breadcrumb',
      'settings.modules.search_label': 'Search settings modules',
      'settings.browse.search_label': 'Search stored settings',
      'settings.modules.navigation_label': 'Settings modules',
      'settings.modules_form.revert_field': 'Revert {field}',
    },
  });
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener() {},
    removeEventListener() {},
  }));
});

afterEach(() => vi.unstubAllGlobals());

test('admin shell has one main, four labelled nav landmarks, and H1 before dialog headings', () => {
  render(
    <AdminLayout>
      <ModulesEdit modules={[]} />
    </AdminLayout>,
  );
  expect(screen.getAllByRole('main')).toHaveLength(1);
  expect(screen.getAllByRole('navigation')).toHaveLength(4);
  for (const label of ['Section navigation', 'Footer links', 'Breadcrumb', 'Settings modules']) {
    expect(screen.getByRole('navigation', { name: label })).toBeInTheDocument();
  }
  expect(screen.getAllByRole('heading')[0].tagName).toBe('H1');
  expect(screen.getByRole('searchbox', { name: 'Search settings modules' })).toBeInTheDocument();
});

test('Revert button names its field and Browse searchbox has a translated label', () => {
  render(
    <>
      <FieldSource
        field={{
          name: 'smtp_host',
          db_override: true,
          type: 'string',
          value: '',
          default: '',
          description: '',
          is_secret: false,
          requires_restart: false,
          group: null,
          env_var: 'SM_TEST_SETTING',
        }}
        label="SMTP host"
        value=""
        modified={false}
        onReset={() => {}}
      />
      <Browse
        settings={[]}
        pagination={{ page: 1, per_page: 20, total: 0 }}
        counts={{ all: 0, system: 0, tenant: 0, user: 0 }}
        filters={{ scope: 'all', q: '' }}
      />
    </>,
  );
  expect(screen.getByRole('button', { name: 'Revert SMTP host' })).toBeInTheDocument();
  expect(screen.getByRole('searchbox', { name: 'Search stored settings' })).toBeInTheDocument();
});
