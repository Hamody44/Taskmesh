import { beforeEach, describe, expect, it } from 'vitest';
import { highlightCode, resolveLanguage } from './highlight';

/** Tests for the lazy Shiki highlighting module: language resolution
 * (aliases, unknown/missing/invalid names) and token production
 * (python/js/json highlight, oversized and empty fallbacks, cache). */

describe('resolveLanguage', () => {
  it('maps supported languages directly', () => {
    expect(resolveLanguage('python')).toBe('python');
    expect(resolveLanguage('JSON')).toBe('json');
    expect(resolveLanguage(' TypeScript ')).toBe('typescript');
  });

  it('resolves common aliases', () => {
    expect(resolveLanguage('py')).toBe('python');
    expect(resolveLanguage('js')).toBe('javascript');
    expect(resolveLanguage('ts')).toBe('typescript');
    expect(resolveLanguage('shell')).toBe('bash');
    expect(resolveLanguage('sh')).toBe('bash');
    expect(resolveLanguage('yml')).toBe('yaml');
    expect(resolveLanguage('c++')).toBe('cpp');
    expect(resolveLanguage('hpp')).toBe('cpp');
  });

  it('falls back to plain text for unknown, missing and invalid names', () => {
    expect(resolveLanguage('notalang')).toBeNull();
    expect(resolveLanguage('brainfuck')).toBeNull();
    expect(resolveLanguage(undefined)).toBeNull();
    expect(resolveLanguage('')).toBeNull();
    expect(resolveLanguage('   ')).toBeNull();
    expect(resolveLanguage('<script>')).toBeNull();
    expect(resolveLanguage('text')).toBeNull();
    expect(resolveLanguage('txt')).toBeNull();
  });
});

describe('highlightCode', () => {
  beforeEach(() => {
    // Cache is module-level; tests below use distinct code strings so no
    // explicit clearing is needed.
  });

  it('highlights python code into colored tokens', async () => {
    const result = await highlightCode('def greet(name):\n    return f"hi {name}"', 'python');
    expect(result).not.toBeNull();
    expect(result?.lang).toBe('python');
    expect(result?.lines.length).toBe(2);
    const flat = result!.lines.flat();
    expect(flat.some((t) => t.content === 'def' && t.color)).toBe(true);
  });

  it('highlights javascript code', async () => {
    const result = await highlightCode('const x = 42;\nconsole.log(x);', 'js');
    expect(result?.lang).toBe('javascript');
    expect(result?.lines.length).toBe(2);
  });

  it('highlights json code', async () => {
    const result = await highlightCode('{"key": "value", "n": 1}', 'json');
    expect(result?.lang).toBe('json');
    expect(result?.lines[0].some((t) => t.content.includes('key'))).toBe(true);
  });

  it('returns null for unsupported languages (plain-text fallback)', async () => {
    expect(await highlightCode('say "hi"', 'notalang')).toBeNull();
    expect(await highlightCode('say "hi"', undefined)).toBeNull();
    expect(await highlightCode('', 'python')).toBeNull();
  });

  it('returns null for oversized code instead of freezing the browser', async () => {
    const huge = 'x = 1\n' + '# pad\n'.repeat(1) + 'a'.repeat(100_001);
    expect(await highlightCode(huge, 'python')).toBeNull();
  });

  it('caches repeated identical blocks (same object returned)', async () => {
    const code = 'print("cache-me")\n'.repeat(3);
    const first = await highlightCode(code, 'python');
    const second = await highlightCode(code, 'python');
    expect(second).toBe(first);
  });

  it('preserves indentation and whitespace in token content', async () => {
    const code = 'if True:\n        x = 1';
    const result = await highlightCode(code, 'python');
    const joined = result!.lines
      .map((line) => line.map((t) => t.content).join(''))
      .join('\n');
    expect(joined).toBe(code);
  });
});
