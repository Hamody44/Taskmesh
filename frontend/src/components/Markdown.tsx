import { useMemo, type ReactNode } from 'react';
import CodeBlock from './CodeBlock';

/** Lightweight, dependency-free Markdown renderer built from React
 * elements only — no dangerouslySetInnerHTML, so model output can never
 * inject HTML or scripts. Supports the subset that matters for assistant
 * replies: fenced code, headings, lists (incl. task lists), blockquotes,
 * tables, rules, bold/italic, inline code and safe http(s) links.
 * Prose stays RTL; code, inline code and tables render LTR. */

const SAFE_URL = /^https?:\/\//i;

function renderInline(text: string, keyBase: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*([^*]+)\*\*)|(`([^`]+)`)|(\*([^*\n]+)\*)|(\[([^\]]+)\]\(([^)\s]+)\))/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let i = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const key = `${keyBase}-i${i++}`;
    if (match[1]) {
      nodes.push(<strong key={key}>{match[2]}</strong>);
    } else if (match[3]) {
      nodes.push(<code key={key} dir="ltr" className="inline-code">{match[4]}</code>);
    } else if (match[5]) {
      nodes.push(<em key={key}>{match[6]}</em>);
    } else if (match[7] && SAFE_URL.test(match[9])) {
      nodes.push(
        <a key={key} href={match[9]} target="_blank" rel="noreferrer">{match[8]}</a>,
      );
    } else {
      nodes.push(match[0]);
    }
    last = match.index + match[0].length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function renderTable(lines: string[], keyBase: string): ReactNode {
  const rows = lines.map((line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim()));
  const header = rows[0];
  const body = rows.slice(2);
  return (
    <div className="md-table-wrap" dir="ltr" key={`${keyBase}-table`}>
      <table className="md-table">
        <thead>
          <tr>{header.map((cell, ci) => <th key={ci}>{renderInline(cell, `${keyBase}-h${ci}`)}</th>)}</tr>
        </thead>
        <tbody>
          {body.map((row, ri) => (
            <tr key={ri}>{row.map((cell, ci) => <td key={ci}>{renderInline(cell, `${keyBase}-c${ri}-${ci}`)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function renderBlocks(text: string): ReactNode[] {
  const lines = text.split('\n');
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;
  const nextKey = () => `b${key++}`;

  while (i < lines.length) {
    const line = lines[i];

    if (line.trimStart().startsWith('```')) {
      const lang = line.trim().slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trimStart().startsWith('```')) {
        codeLines.push(lines[i]);
        i += 1;
      }
      i += 1;
      blocks.push(<CodeBlock key={nextKey()} code={codeLines.join('\n')} language={lang || undefined} collapsible />);
      continue;
    }

    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      const level = heading[1].length;
      const content = renderInline(heading[2], nextKey());
      if (level === 1) blocks.push(<h3 key={nextKey()} className="md-h">{content}</h3>);
      else if (level === 2) blocks.push(<h4 key={nextKey()} className="md-h">{content}</h4>);
      else blocks.push(<h5 key={nextKey()} className="md-h">{content}</h5>);
      i += 1;
      continue;
    }

    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
      blocks.push(<hr key={nextKey()} className="md-hr" />);
      i += 1;
      continue;
    }

    if (line.trimStart().startsWith('>')) {
      const quote: string[] = [];
      while (i < lines.length && lines[i].trimStart().startsWith('>')) {
        quote.push(lines[i].trimStart().replace(/^>\s?/, ''));
        i += 1;
      }
      blocks.push(
        <blockquote key={nextKey()} className="md-quote">
          {renderBlocks(quote.join('\n'))}
        </blockquote>,
      );
      continue;
    }

    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      const tableLines: string[] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        tableLines.push(lines[i]);
        i += 1;
      }
      blocks.push(renderTable(tableLines, nextKey()));
      continue;
    }

    const listItem = /^\s*([-*]|\d+\.)\s+(.*)$/.exec(line);
    if (listItem) {
      const ordered = /\d+\./.test(listItem[1]);
      const items: string[] = [];
      while (i < lines.length) {
        const m = /^\s*([-*]|\d+\.)\s+(.*)$/.exec(lines[i]);
        if (!m || /\d+\./.test(m[1]) !== ordered) break;
        const item = m[2];
        const task = /^\[( |x|X)\]\s+(.*)$/.exec(item);
        if (task) {
          items.push(`\u0000${task[1].toLowerCase() === 'x' ? '☑' : '☐'}\u0001${task[2]}`);
        } else {
          items.push(item);
        }
        i += 1;
      }
      const ListTag = ordered ? 'ol' : 'ul';
      blocks.push(
        <ListTag key={nextKey()} className="md-list">
          {items.map((item, idx) => {
            if (item.startsWith('\u0000')) {
              const marker = item.slice(1, item.indexOf('\u0001'));
              const rest = item.slice(item.indexOf('\u0001') + 1);
              return <li key={idx} className="md-task">{marker} {renderInline(rest, `${nextKey()}-t${idx}`)}</li>;
            }
            return <li key={idx}>{renderInline(item, `${nextKey()}-l${idx}`)}</li>;
          })}
        </ListTag>,
      );
      continue;
    }

    if (line.trim() === '') {
      i += 1;
      continue;
    }

    const para: string[] = [];
    while (i < lines.length && lines[i].trim() !== ''
      && !lines[i].trimStart().startsWith('```')
      && !/^(#{1,4})\s/.test(lines[i])
      && !/^\s*([-*]|\d+\.)\s+/.test(lines[i])
      && !lines[i].trimStart().startsWith('>')
      && !/^\s*\|.*\|\s*$/.test(lines[i])) {
      para.push(lines[i]);
      i += 1;
    }
    blocks.push(<p key={nextKey()} className="md-p">{renderInline(para.join('\n'), nextKey())}</p>);
  }

  return blocks;
}

export default function Markdown({ text }: { text: string }) {
  const blocks = useMemo(() => renderBlocks(text), [text]);
  return <div className="md-body">{blocks}</div>;
}
