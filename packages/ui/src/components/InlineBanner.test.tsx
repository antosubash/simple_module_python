import { render, screen } from '@testing-library/react';
import { AlertTriangle, Info } from 'lucide-react';
import { describe, expect, test } from 'vitest';

import { InlineBanner } from './InlineBanner';

describe('InlineBanner', () => {
  test('renders title, optional description, action, and hides the decorative icon', () => {
    const { container } = render(
      <InlineBanner
        icon={Info}
        title="Mailer not configured"
        description="Outbound invitations are logged instead of sent."
        action={<button type="button">Configure</button>}
      />,
    );

    expect(screen.getByText('Mailer not configured')).toBeInTheDocument();
    const description = screen.getByText('Outbound invitations are logged instead of sent.');
    expect(description).toHaveClass('text-muted-foreground');
    expect(screen.getByRole('button', { name: 'Configure' })).toBeInTheDocument();
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  test('omits description and action when not provided', () => {
    render(<InlineBanner icon={Info} title="Single line notice" />);
    expect(screen.getByText('Single line notice')).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
  });

  test('uses full-opacity text-amber-800 on warning descriptions for light-mode contrast', () => {
    render(
      <InlineBanner
        icon={AlertTriangle}
        tone="warning"
        title="Worker offline"
        description="Background jobs are queued until a worker reconnects."
      />,
    );

    const description = screen.getByText('Background jobs are queued until a worker reconnects.');
    expect(description).toHaveClass('text-amber-800');
    expect(description).not.toHaveClass('text-amber-800/80');
    expect(description).toHaveClass('dark:text-amber-200/70');
  });
});
