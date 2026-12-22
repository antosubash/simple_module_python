import { render } from '@testing-library/react';
import { Table, TableBody, TableCell, TableRow } from './table';

describe('Table', () => {
  it('adds the phone card layout only when stacked', () => {
    const { container, rerender } = render(
      <Table>
        <TableBody>
          <TableRow>
            <TableCell label="Email">a@b.c</TableCell>
          </TableRow>
        </TableBody>
      </Table>,
    );
    const table = () => container.querySelector('table') as HTMLElement;
    expect(table().className).not.toContain('max-sm:');
    rerender(
      <Table stacked>
        <TableBody>
          <TableRow>
            <TableCell label="Email">a@b.c</TableCell>
          </TableRow>
        </TableBody>
      </Table>,
    );
    expect(table().className).toContain('max-sm:[&_td]:flex');
    expect(container.querySelector('td')?.getAttribute('data-label')).toBe('Email');
  });
});
