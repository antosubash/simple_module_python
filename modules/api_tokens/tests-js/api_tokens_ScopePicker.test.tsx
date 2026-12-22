import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { ScopePicker } from '../api_tokens/ui/components/ScopePicker';

afterEach(cleanup);

const groups = [
  {
    name: 'contacts',
    label: 'Contacts',
    scopes: [
      { key: 'contacts.view', label: 'View contacts' },
      { key: 'contacts.create', label: '' },
    ],
  },
];

test('groups scopes under a labelled fieldset and shows label plus key', async () => {
  const onChange = vi.fn();
  render(<ScopePicker idPrefix="s" groups={groups} selected={[]} onChange={onChange} />);
  expect(screen.getByRole('group', { name: 'Contacts' })).toBeInTheDocument();
  expect(screen.getByText('contacts.view')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('checkbox', { name: /View contacts/ }));
  expect(onChange).toHaveBeenCalledWith(['contacts.view']);
  // A scope without a catalogue label still reads as its key.
  expect(screen.getByRole('checkbox', { name: 'contacts.create' })).toBeInTheDocument();
});
