import { useEffect, useState } from 'react';
import CopyButton from './CopyButton';
import { highlightCode, type HighlightResult } from '../lib/highlight';

interface Props {
  code: string;
  language?: string;
  filename?: string;
  collapsible?: boolean;
}

/** Left-to-right code block with a copy button, a language label and
 * optional filename. Copying always uses the full source string passed in
 * — never the DOM content — so collapsing, highlighting and streaming do
 * not affect what is copied. Syntax highlighting runs lazily, debounced
 * after the code stops changing (never per streaming chunk), and renders
 * Shiki tokens as plain React spans — no raw HTML is ever injected.
 * Horizontal scrolling keeps long lines from breaking the page. */

// Debounce window: during streaming the code changes every flush, so the
// timer keeps resetting and highlighting only runs once the block settles.
const HIGHLIGHT_DEBOUNCE_MS = 400;

export default function CodeBlock({ code, language, filename, collapsible }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [highlighted, setHighlighted] = useState<HighlightResult | null>(null);
  const MAX_HEIGHT = 420;
  const long = collapsible && code.length > 4000;

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      highlightCode(code, language).then((result) => {
        if (!cancelled) setHighlighted(result);
      });
    }, HIGHLIGHT_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [code, language]);

  return (
    <div className="code-block" dir="ltr">
      <div className="code-block-head">
        <span className="code-lang">{language || 'code'}</span>
        {filename && <span className="code-filename">{filename}</span>}
        <span className="code-head-actions">
          {long && (
            <button type="button" className="code-expand"
              onClick={() => setExpanded(!expanded)}>
              {expanded ? '▾ تصغير' : '▸ عرض كامل'}
            </button>
          )}
          <CopyButton text={code} compact />
        </span>
      </div>
      <pre className="code-block-body"
        style={long && !expanded ? { maxHeight: MAX_HEIGHT } : undefined}>
        {highlighted ? (
          <code>
            {highlighted.lines.map((line, li) => (
              <span key={li}>
                {li > 0 && '\n'}
                {line.map((token, ti) => (
                  <span key={ti}
                    style={tokenStyle(token)}>{token.content}</span>
                ))}
              </span>
            ))}
          </code>
        ) : (
          <code>{code}</code>
        )}
      </pre>
    </div>
  );
}

function tokenStyle(token: HighlightResult['lines'][number][number]) {
  const style: Record<string, string> = {};
  if (token.color) style.color = token.color;
  if (token.italic) style.fontStyle = 'italic';
  if (token.bold) style.fontWeight = '600';
  return style;
}
