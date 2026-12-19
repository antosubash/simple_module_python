import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, test, vi } from 'vitest';
import { SegmentedControl } from './SegmentedControl';

const OPTIONS = [
  { value: 'all', label: 'All', count: 12 },
  { value: 'active', label: 'Active' },
  { value: 'archived', label: 'Archived', disabled: true },
];

function Harness({ initial = 'all' }: { initial?: string }) {
  const [value, setValue] = useState(initial);
  return (
    <SegmentedControl
      value={value}
      onChange={setValue}
      options={OPTIONS}
      aria-label="Filter by status"
    />
  );
}

describe('SegmentedControl', () => {
  test('renders radiogroup, accessible names, checked state, and disabled guard', () => {
    const onChange = vi.fn();
    render(
      <SegmentedControl
        value="active"
        onChange={onChange}
        options={OPTIONS}
        aria-label="Filter by status"
      />,
    );
    expect(screen.getByRole('radiogroup', { name: 'Filter by status' })).toBeInTheDocument();
    expect(screen.getAllByRole('radio')).toHaveLength(3);
    expect([
      screen.getByRole('radio', { name: 'Active' }).getAttribute('aria-checked'),
      screen.getByRole('radio', { name: 'All 12' }).getAttribute('aria-checked'),
    ]).toEqual(['true', 'false']);

    const archived = screen.getByRole('radio', { name: /Archived/ });
    expect(archived).toBeDisabled();
    fireEvent.click(archived);
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('radio', { name: 'All 12' }));
    expect(onChange).toHaveBeenCalledWith('all');
  });

  test('provides roving tab stop, arrow wrapping over disabled options, Home/End, and fallback', async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <>
        <Harness initial="active" />
        <button type="button">after</button>
      </>,
    );
    await user.tab();
    expect(screen.getByRole('radio', { name: 'Active' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'after' })).toHaveFocus();

    screen.getByRole('radio', { name: 'Active' }).focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('radio', { name: 'All 12' })).toHaveFocus();
    await user.keyboard('{ArrowLeft}{Home}');
    expect(screen.getByRole('radio', { name: 'All 12' })).toHaveFocus();
    await user.keyboard('{End}');
    expect(screen.getByRole('radio', { name: 'Active' })).toHaveFocus();

    rerender(
      <SegmentedControl
        value="gone"
        onChange={() => {}}
        options={OPTIONS}
        aria-label="Filter by status"
      />,
    );
    await user.tab();
    expect(screen.getByRole('radio', { name: 'All 12' })).toHaveFocus();
  });
});
