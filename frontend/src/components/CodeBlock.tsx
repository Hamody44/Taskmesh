import { useState } from 'react';
import CopyButton from './CopyButton';

interface Props {
  code: string;
  language?: string;
  filename?: string;
  collapsible?: boolean;
}

/** Left-to-right code block with a copy button, a language label and
 * optional filename. Copying always uses the full source string passed in
 * — never the DOM content — so collapsing does not affect what is copied.
 * Horizontal scrolling keeps long lines from breaking the page. */
export default function CodeBlock({ code, language, filename, collapsible }: Props) {
  const [expanded, setExpanded] = useState(false);
  const MAX_HEIGHT = 420;
  const long = collapsible && code.length > 4000;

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
        <code>{code}</code>
      </pre>
    </div>
  );
}
