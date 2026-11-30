import { Fragment, type ReactNode } from 'react';

// Matches reST double-backtick (``code``) before Markdown single-backtick (`code`).
const INLINE_CODE_PATTERN = /``([^`\n]+?)``|`([^`\n]+?)`/g;

const CODE_CLASS = 'rounded bg-muted px-1 py-0.5 font-mono text-[12px] text-foreground';

/**
 * Renders reST (``name``) and Markdown (`name`) inline code spans as styled
 * `<code>` elements without HTML injection. Plain strings return as-is.
 */
export function renderInlineCode(text: string): ReactNode {
  if (!text.includes('`')) return text;

  const nodes: ReactNode[] = [];
  let lastIndex = 0;
  let key = 0;

  for (const match of text.matchAll(INLINE_CODE_PATTERN)) {
    const start = match.index ?? 0;
    if (start > lastIndex) {
      nodes.push(<Fragment key={key++}>{text.slice(lastIndex, start)}</Fragment>);
    }
    const code = match[1] ?? match[2] ?? '';
    nodes.push(
      <code key={key++} className={CODE_CLASS}>
        {code}
      </code>,
    );
    lastIndex = start + match[0].length;
  }

  if (nodes.length === 0) return text;
  if (lastIndex < text.length) {
    nodes.push(<Fragment key={key++}>{text.slice(lastIndex)}</Fragment>);
  }
  return nodes;
}
