import { configureI18n } from '@simple-module-py/i18n';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, test, vi } from 'vitest';
import de from '../../../../framework/hosting/simple_module_hosting/ui_locales/de.json';
import en from '../../../../framework/hosting/simple_module_hosting/ui_locales/en.json';
import es from '../../../../framework/hosting/simple_module_hosting/ui_locales/es.json';
import { useRelativeTime } from '../hooks/use-relative-time';
import { reportClientError } from '../lib/client-errors';
import type { MenuItem } from '../types';
import { findSection } from './AppTopbar';
import { ErrorBoundary } from './ErrorBoundary';
import { InterpolatedText } from './InterpolatedText';
import { PaginationBar } from './PaginationBar';
import { Calendar } from './ui/calendar';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from './ui/dialog';
import { Sheet, SheetContent, SheetDescription, SheetTitle } from './ui/sheet';

vi.mock('../lib/client-errors', () => ({ reportClientError: vi.fn() }));
beforeEach(() => {
  configureI18n({
    locale: 'en',
    messages: {
      'ui.actions.close': en.actions.close,
      'ui.pagination.showing': 'Showing {from}–{to} of {total}',
      'ui.pagination.previous': 'Previous',
      'ui.pagination.next': 'Next',
      'ui.relative_time.hours_ago': '{count}h ago',
      'ui.relative_time.in_days': 'in {count}d',
      'ui.relative_time.expired': 'expired',
      'ui.relative_time.unknown': 'unknown',
    },
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const err = new Error('broken page');
function Broken(): never {
  throw err;
}
function TimeProbe({ iso }: { iso: string | null | undefined }) {
  const { ago, until } = useRelativeTime();
  return (
    <>
      <span data-testid="ago">{ago(iso)}</span>
      <span data-testid="until">{until(iso)}</span>
    </>
  );
}

describe('UiWidgets', () => {
  test('InterpolatedText places child at placeholder and handles missing/repeated placeholders', () => {
    const t = (tpl: string) => (slot: string) => tpl.replace('{value}', slot);
    const { container, rerender } = render(
      <InterpolatedText render={t('Your role does not include {value}.')}>
        <code>settings.manage</code>
      </InterpolatedText>,
    );
    expect(container.textContent).toBe('Your role does not include settings.manage.');
    expect(screen.getByText('settings.manage').tagName).toBe('CODE');
    expect(container.textContent).not.toContain('\u0000');
    rerender(
      <InterpolatedText render={t('{value} of 42 granted')}>
        <b>7</b>
      </InterpolatedText>,
    );
    expect(container.textContent).toBe('7 of 42 granted');
    rerender(
      <InterpolatedText render={() => 'Permiso insuficiente.'}>
        <code>settings.manage</code>
      </InterpolatedText>,
    );
    expect(container.textContent).toBe('Permiso insuficiente. settings.manage');
    rerender(
      <InterpolatedText render={(s) => `A${s}B${s}C`}>
        <b>x</b>
      </InterpolatedText>,
    );
    expect(container.textContent).toBe('AxBC');
  });

  test('PaginationBar pages, disables bounds, and handles empty/single-page modes', () => {
    const onPageChange = vi.fn();
    const { container, rerender } = render(
      <PaginationBar page={2} perPage={10} total={25} onPageChange={onPageChange} />,
    );
    expect(screen.getByText('Showing 11–20 of 25')).toBeTruthy();
    fireEvent.click(screen.getByText('Next'));
    fireEvent.click(screen.getByText('Previous'));
    expect([onPageChange.mock.calls[0][0], onPageChange.mock.calls[1][0]]).toEqual([3, 1]);
    rerender(<PaginationBar page={1} perPage={10} total={0} onPageChange={() => {}} />);
    expect((screen.getByText('Previous') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByText('Next') as HTMLButtonElement).disabled).toBe(true);
    rerender(
      <PaginationBar page={1} perPage={10} total={5} hideWhenSinglePage onPageChange={() => {}} />,
    );
    expect(container.firstChild).toBeNull();
  });

  test('ErrorBoundary, findSection, Calendar, and useRelativeTime', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const onError = vi.fn();
    render(
      <ErrorBoundary onError={onError} fallback={() => <p>Recovered</p>}>
        <Broken />
      </ErrorBoundary>,
    );
    expect(screen.getByText('Recovered')).toBeTruthy();
    expect(reportClientError).toHaveBeenCalledWith(
      err,
      expect.objectContaining({ componentStack: expect.any(String) }),
    );
    expect(onError).toHaveBeenCalled();

    const item = (label: string, url: string): MenuItem => ({ label, url, icon: 'grid' });
    const nav = [item('Users', '/users/admin'), item('Files', '/file-storage/')];
    expect([
      findSection(nav, '/users/admin')?.label,
      findSection(nav, '/file-storage')?.label,
      findSection(nav, null),
      findSection(nav, '/users'),
      findSection([nav[1]], '/users/admin'),
    ]).toEqual(['Users', 'Files', null, null, null]);

    render(<Calendar month={new Date(2026, 0, 1)} />);
    expect(screen.getByRole('grid').className).toContain('border-collapse');
    expect(screen.getByText('January 2026')).toBeInTheDocument();
    expect(screen.getAllByRole('gridcell').length).toBeGreaterThan(27);

    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-09-03T12:00:00Z'));
    const { rerender } = render(<TimeProbe iso="2026-09-03T09:00:00Z" />);
    expect([
      screen.getByTestId('ago').textContent,
      screen.getByTestId('until').textContent,
    ]).toEqual(['3h ago', 'expired']);
    rerender(<TimeProbe iso="2026-09-05T12:00:00Z" />);
    expect(screen.getByTestId('until').textContent).toBe('in 2d');
    rerender(<TimeProbe iso={null} />);
    expect([
      screen.getByTestId('ago').textContent,
      screen.getByTestId('until').textContent,
    ]).toEqual(['unknown', 'unknown']);
  });

  it.each([
    {
      name: 'Sheet',
      Root: Sheet,
      Content: SheetContent,
      Title: SheetTitle,
      Description: SheetDescription,
    },
    {
      name: 'Dialog',
      Root: Dialog,
      Content: DialogContent,
      Title: DialogTitle,
      Description: DialogDescription,
    },
  ])(
    '$name close button supports custom class, locale updates, dismissal, and showCloseButton=false',
    ({ Root, Content, Title, Description }) => {
      const onOpenChange = vi.fn();
      const { rerender } = render(
        <Root open onOpenChange={onOpenChange}>
          <Content closeButtonClassName="min-h-12 min-w-12 text-destructive">
            <Title>D</Title>
            <Description>I</Description>
          </Content>
        </Root>,
      );
      expect(screen.getByRole('button', { name: 'Close' })).toHaveClass(
        'min-h-12',
        'min-w-12',
        'text-destructive',
      );
      expect(screen.getByRole('dialog')).not.toHaveAttribute('closeButtonClassName');
      act(() =>
        configureI18n({ locale: 'de', messages: { 'ui.actions.close': de.actions.close } }),
      );
      fireEvent.click(screen.getByRole('button', { name: 'Schließen' }));
      expect(onOpenChange).toHaveBeenCalledWith(false);
      rerender(
        <Root open>
          <Content showCloseButton={false}>
            <Title>D</Title>
            <Description>I</Description>
          </Content>
        </Root>,
      );
      expect(screen.queryByRole('button', { name: 'Schließen' })).not.toBeInTheDocument();
    },
  );

  it('translates optional dialog footer close button', () => {
    configureI18n({ locale: 'es', messages: { 'ui.actions.close': es.actions.close } });
    render(
      <Dialog open>
        <DialogContent showCloseButton={false}>
          <DialogTitle>D</DialogTitle>
          <DialogDescription>I</DialogDescription>
          <DialogFooter showCloseButton />
        </DialogContent>
      </Dialog>,
    );
    expect(screen.getByRole('button', { name: 'Cerrar' })).toBeInTheDocument();
  });
});
