import { describe, expect, it } from 'vitest';
import type { ReactElement, ReactNode } from 'react';
import { renderBlocks } from './Markdown';
import CodeBlock from './CodeBlock';

/** Structural compatibility tests for the dependency-free Markdown
 * renderer (Streamdown evaluation, Option D). The renderer is exercised
 * through its pure renderBlocks() output — plain React element trees —
 * so no DOM is needed. These tests pin the streaming-safe behavior that
 * Streamdown would have to match before any replacement is considered:
 * incomplete fences/markdown must not break, links stay http(s)-only,
 * model HTML never executes, and code reaches CodeBlock raw. */

function elements(node: ReactNode): ReactElement[] {
  const found: ReactElement[] = [];
  const visit = (child: ReactNode) => {
    if (child === null || child === undefined || typeof child === 'boolean') return;
    if (Array.isArray(child)) { child.forEach(visit); return; }
    if (typeof child === 'object' && 'props' in (child as ReactElement)) {
      const el = child as ReactElement;
      found.push(el);
      visit(el.props.children);
    }
  };
  visit(node);
  return found;
}

function fullText(node: ReactNode): string {
  let out = '';
  const visit = (child: ReactNode) => {
    if (child === null || child === undefined || typeof child === 'boolean') return;
    if (Array.isArray(child)) { child.forEach(visit); return; }
    if (typeof child === 'object' && 'props' in (child as ReactElement)) {
      const el = child as ReactElement;
      if (typeof el.props.children === 'string') out += el.props.children;
      visit(el.props.children);
    } else if (typeof child === 'string') {
      out += child;
    }
  };
  visit(node);
  return out;
}

function codeBlocks(node: ReactNode): ReactElement[] {
  return elements(node).filter((el) => el.type === CodeBlock);
}

describe('Markdown complete documents', () => {
  it('renders headings, bold, italic and inline code', () => {
    const blocks = renderBlocks('# عنوان\n\nنص **عريض** و *مائل* وكود `print(1)` داخل السطر');
    const tags = elements(blocks).map((el) => el.type);
    expect(tags).toContain('h3');
    expect(tags).toContain('p');
    expect(tags).toContain('strong');
    expect(tags).toContain('em');
    const code = elements(blocks).find((el) => el.props.className === 'inline-code');
    expect(code?.props.children).toBe('print(1)');
    expect(code?.props.dir).toBe('ltr');
  });

  it('renders ordered and unordered lists', () => {
    const blocks = renderBlocks('- أول\n- ثانٍ\n\n1. واحد\n2. اثنان');
    const lists = elements(blocks).filter((el) => el.type === 'ul' || el.type === 'ol');
    expect(lists).toHaveLength(2);
  });

  it('renders task lists', () => {
    const blocks = renderBlocks('- [x] منجز\n- [ ] متبقٍ');
    const ul = elements(blocks).find((el) => el.type === 'ul');
    const text = fullText(ul!.props.children);
    expect(text).toContain('☑');
    expect(text).toContain('☐');
  });

  it('renders tables LTR', () => {
    const blocks = renderBlocks('| أ | ب |\n|---|---|\n| 1 | 2 |');
    const wrap = elements(blocks).find((el) => el.props.className === 'md-table-wrap');
    expect(wrap?.props.dir).toBe('ltr');
    expect(fullText(wrap!.props.children)).toContain('1');
  });

  it('renders blockquotes', () => {
    const blocks = renderBlocks('> اقتباس مهم');
    expect(elements(blocks).some((el) => el.type === 'blockquote')).toBe(true);
  });

  it('renders safe http(s) links only, with target blank', () => {
    const blocks = renderBlocks('[موقع](https://example.com) و [نص](ftp://x) و [خطير](javascript:alert(1))');
    const links = elements(blocks).filter((el) => el.type === 'a');
    expect(links).toHaveLength(1);
    expect(links[0].props.href).toBe('https://example.com');
    expect(links[0].props.target).toBe('_blank');
    expect(fullText(blocks)).toContain('javascript:alert(1)');
  });
});

describe('Markdown during streaming (incomplete input)', () => {
  it('renders an incomplete fenced code block with its full content', () => {
    const partial = 'إليك الكود:\n\n```python\ndef f():\n    return 1';
    const blocks = codeBlocks(renderBlocks(partial));
    expect(blocks).toHaveLength(1);
    expect(blocks[0].props.code).toBe('def f():\n    return 1');
    expect(blocks[0].props.language).toBe('python');
  });

  it('renders partial inline formatting as literal text without breaking', () => {
    const blocks = renderBlocks('نص **عريض غير مكتمل و [رابط بدون إغلاق');
    expect(fullText(blocks)).toContain('عريض غير مكتمل');
    expect(elements(blocks).some((el) => el.type === 'strong')).toBe(false);
  });

  it('renders a partial table row as plain paragraph instead of crashing', () => {
    const blocks = renderBlocks('| أ | ب |\n|---|---|\n| 1');
    expect(elements(blocks).length).toBeGreaterThan(0);
  });

  it('renders a partial list item', () => {
    const blocks = renderBlocks('- عنصر أول\n- عنصر ثان');
    const list = elements(blocks).find((el) => el.type === 'ul');
    expect(fullText(list!.props.children)).toContain('عنصر ثان');
  });
});

describe('Markdown security', () => {
  it('never emits dangerouslySetInnerHTML or script elements', () => {
    const hostile = '# مرحبا\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n```html\n<script>x</script>\n```';
    const all = elements(renderBlocks(hostile));
    expect(all.every((el) => el.props.dangerouslySetInnerHTML === undefined)).toBe(true);
    expect(all.every((el) => el.type !== 'script')).toBe(true);
    const htmlBlock = codeBlocks(renderBlocks(hostile))[0];
    expect(htmlBlock.props.code).toContain('<script>');
  });

  it('keeps raw HTML as visible text, never parsed', () => {
    const blocks = renderBlocks('نص <b>عريض</b> مزيف');
    expect(elements(blocks).every((el) => el.type !== 'b')).toBe(true);
    expect(fullText(blocks)).toContain('<b>عريض</b>');
  });
});

describe('Markdown code and diffs reach CodeBlock raw', () => {
  it('passes code without fences and keeps Arabic prose outside LTR blocks', () => {
    const blocks = renderBlocks('شرح بالعربية:\n\n```bash\ngit push origin main\n```');
    const block = codeBlocks(blocks)[0];
    expect(block.props.code).toBe('git push origin main');
    expect(block.props.language).toBe('bash');
  });

  it('passes a unified diff to CodeBlock byte-for-byte', () => {
    const diff = '--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-old\n+new';
    const blocks = renderBlocks('```diff\n' + diff + '\n```');
    expect(codeBlocks(blocks)[0].props.code).toBe(diff);
  });

  it('supports Arabic prose next to code', () => {
    const blocks = renderBlocks('هذا شرح عربي طويل جدا ' + 'كلمة '.repeat(50) + '\n\n```json\n{"ok": true}\n```');
    expect(fullText(blocks)).toContain('هذا شرح عربي');
    expect(codeBlocks(blocks)).toHaveLength(1);
  });
});

describe('Markdown scale (streaming flush re-parses)', () => {
  it('parses a long response (200 sections) without crashing', () => {
    const long = (Array.from({ length: 200 }, (_, i) =>
      `## قسم ${i}\n\nفقرة عربية **مهمة** رقم ${i}\n\n\`\`\`python\nx = ${i}\n\`\`\`\n`).join(''));
    expect(long.length).toBeGreaterThan(10_000);
    const blocks = renderBlocks(long);
    expect(codeBlocks(blocks)).toHaveLength(200);
  });
});
