import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Trash2 } from 'lucide-react';
import type React from 'react';
import { StrictMode, useState } from 'react';
import { describe, expect, test, vi } from 'vitest';
import { ConfirmActionDialog } from './ConfirmActionDialog';
import * as Menu from './ui/dropdown-menu';

function renderDialog(props: Partial<React.ComponentProps<typeof ConfirmActionDialog>> = {}) {
  const onConfirm = vi.fn();
  const onOpenChange = vi.fn();
  render(
    <ConfirmActionDialog
      open
      onOpenChange={onOpenChange}
      icon={Trash2}
      title="Delete project"
      description="Removes data."
      confirmLabel="Delete"
      cancelLabel="Cancel"
      onConfirm={onConfirm}
      {...props}
    />,
  );
  return { onConfirm, onOpenChange };
}

function FocusDialog({
  onCloseAutoFocus,
  removeOpener = false,
  disableOpener = false,
  children,
  menuOpener = false,
}: {
  onCloseAutoFocus?: React.ComponentProps<typeof ConfirmActionDialog>['onCloseAutoFocus'];
  removeOpener?: boolean;
  disableOpener?: boolean;
  children?: React.ReactNode;
  menuOpener?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <StrictMode>
      {!removeOpener &&
        (menuOpener ? (
          <Menu.DropdownMenu defaultOpen>
            <Menu.DropdownMenuTrigger>Actions</Menu.DropdownMenuTrigger>
            <Menu.DropdownMenuContent>
              <Menu.DropdownMenuItem onSelect={() => setOpen(true)}>
                Open confirmation
              </Menu.DropdownMenuItem>
            </Menu.DropdownMenuContent>
          </Menu.DropdownMenu>
        ) : (
          <button type="button" disabled={disableOpener} onClick={() => setOpen(true)}>
            Open confirmation
          </button>
        ))}
      <button type="button" onClick={() => setOpen(true)}>
        Focus destination
      </button>
      <ConfirmActionDialog
        open={open}
        onOpenChange={setOpen}
        onCloseAutoFocus={onCloseAutoFocus}
        icon={Trash2}
        title="Delete project"
        description="Removes data."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        onConfirm={() => {}}
      >
        {children}
      </ConfirmActionDialog>
    </StrictMode>
  );
}

function openConfirmation() {
  const opener = screen.getByRole('button', { name: 'Open confirmation' });
  opener.focus();
  fireEvent.click(opener);
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  return opener;
}

describe('ConfirmActionDialog', () => {
  test('restores opener focus on Escape, respects caller-moved/child/prevented autofocus, and ignores stale opener on immediate reopen', async () => {
    const onCloseAutoFocus = vi.fn();
    const { rerender } = render(<FocusDialog onCloseAutoFocus={onCloseAutoFocus} />);
    const destination = screen.getByRole('button', { name: 'Focus destination' });
    const opener = openConfirmation();
    fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Escape' });
    await waitFor(() => expect(opener).toHaveFocus());

    // Closing action moves focus to a distinct element before delayed autofocus runs.
    onCloseAutoFocus.mockClear();
    openConfirmation();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    destination.focus();
    await waitFor(() => expect(onCloseAutoFocus).toHaveBeenCalledTimes(1));
    expect(destination).toHaveFocus();

    // Immediate reopen before delayed autofocus must keep focus inside the new dialog.
    onCloseAutoFocus.mockClear();
    openConfirmation();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    destination.focus();
    fireEvent.click(destination);
    await waitFor(() => expect(onCloseAutoFocus).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(destination).toHaveFocus());

    // Reopening with an initially focused child must not restore the immediately preceding opener.
    onCloseAutoFocus.mockClear();
    openConfirmation();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(opener).toHaveFocus());
    onCloseAutoFocus.mockClear();
    rerender(
      <FocusDialog onCloseAutoFocus={onCloseAutoFocus}>
        <input aria-label="Dialog input" ref={(i) => i?.focus()} />
      </FocusDialog>,
    );
    destination.focus();
    fireEvent.click(destination);
    expect(screen.getByRole('textbox')).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(onCloseAutoFocus).toHaveBeenCalledTimes(1));
    expect(opener).not.toHaveFocus();

    rerender(
      <FocusDialog
        onCloseAutoFocus={(e) => {
          e.preventDefault();
          screen.getByRole('button', { name: 'Focus destination' }).focus();
        }}
      />,
    );
    openConfirmation();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(destination).toHaveFocus());
  });

  test.each(['removed', 'disabled', 'menu'])('closes safely when opener is %s', async (mode) => {
    const onCloseAutoFocus = vi.fn();
    const { rerender } = render(
      <FocusDialog menuOpener={mode === 'menu'} onCloseAutoFocus={onCloseAutoFocus} />,
    );
    if (mode === 'menu') {
      const item = screen.getByRole('menuitem', { name: 'Open confirmation' });
      item.focus();
      fireEvent.click(item);
    } else openConfirmation();
    rerender(
      <FocusDialog
        menuOpener={mode === 'menu'}
        onCloseAutoFocus={onCloseAutoFocus}
        removeOpener={mode !== 'disabled'}
        disableOpener={mode === 'disabled'}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(onCloseAutoFocus).toHaveBeenCalledTimes(1));
    expect(document.body).toHaveFocus();
  });

  test('auto-closes when busy omitted and gates confirm on typed confirmation and busy', () => {
    const { onConfirm, onOpenChange } = renderDialog({ children: <p>flag: beta-search</p> });
    expect([
      screen.getByText('Delete project'),
      screen.getByText('flag: beta-search'),
    ]).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledWith(false);
    cleanup();

    renderDialog({ open: false });
    expect(screen.queryByText('Delete project')).not.toBeInTheDocument();
    cleanup();

    const gated = renderDialog({
      busy: false,
      confirmText: { expected: 'atlas', label: 'Type atlas to confirm' },
    });
    const confirmBtn = screen.getByRole('button', { name: 'Delete' });
    expect(confirmBtn).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Type atlas to confirm'), {
      target: { value: 'ATLAS' },
    });
    expect(confirmBtn).toBeEnabled();
    fireEvent.click(confirmBtn);
    expect(gated.onConfirm).toHaveBeenCalledTimes(1);
    expect(gated.onOpenChange).not.toHaveBeenCalled();
    cleanup();

    renderDialog({ busy: true });
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled();
  });
});
