import { describe, expect, it } from 'vitest';
import { renderBlocks } from '../components/Markdown';

/** Phase 3 benchmark: how expensive is the current non-virtualized
 * message list? No browser profiling exists in this repo, so these are
 * honest Node measurements of the two costs the main thread pays:
 * (1) Markdown parsing of whole conversations (initial load), and
 * (2) Shiki tokenization of long code blocks.
 * React rendering/DOM costs are analyzed qualitatively in the PR. */

function message(i: number): string {
  return [
    `## نتيجة المهمة رقم ${i}`,
    '',
    'هذه فقرة شرح عربية تحتوي **تنسيقاً** و `كوداً سطرّياً` ورابطاً [للمستند](https://example.com/doc).',
    '',
    '```python',
    'def process(items):',
    '    total = 0',
    ...Array.from({ length: 30 }, (_, k) => `    total += items[${k}] * ${k}`),
    '    return total',
    '```',
    '',
    '- خطوة أولى مكتملة',
    '- [x] خطوة ثانية',
    '- خطوة ثالثة',
    '',
    '---',
    '',
  ].join('\n');
}

function conversation(n: number): string {
  return Array.from({ length: n }, (_, i) => message(i)).join('\n');
}

function timeMs(fn: () => void): number {
  const start = performance.now();
  fn();
  return performance.now() - start;
}

describe('benchmark: conversation-scale Markdown parsing', () => {
  it.each([50, 100, 300, 500])('parses %i messages', (n) => {
    const text = conversation(n);
    const first = timeMs(() => renderBlocks(text));
    const second = timeMs(() => renderBlocks(text));
    console.log(`[bench] ${n} messages (${(text.length / 1024).toFixed(0)}KB): first=${first.toFixed(1)}ms second=${second.toFixed(1)}ms`);
    expect(first).toBeLessThan(5000);
  });

  it('parses one very long message (50KB prose + 20KB code)', () => {
    const prose = 'فقرة طويلة جدا ' + 'كلمة عربية '.repeat(4000);
    const code = '```python\n' + Array.from({ length: 500 }, (_, i) => `x${i} = ${i} * 2`).join('\n') + '\n```';
    const ms = timeMs(() => renderBlocks(`${prose}\n\n${code}`));
    console.log(`[bench] single long message (${((prose.length + code.length) / 1024).toFixed(0)}KB): ${ms.toFixed(1)}ms`);
    expect(ms).toBeLessThan(5000);
  });

});
