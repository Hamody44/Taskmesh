/** Lazy Shiki-based syntax highlighting.
 *
 * The highlighter is created once, on demand, from a fixed set of bundled
 * grammars and the One Dark Pro theme, using the JavaScript regex engine
 * (no WASM). Results are token data rendered as React spans by CodeBlock —
 * never raw HTML, so highlighted output cannot inject markup. Unknown,
 * missing or invalid languages, empty code and oversized blocks all fall
 * back to plain text. A small LRU-style cache avoids re-tokenizing
 * identical blocks. */
import type { HighlighterCore } from 'shiki/core';

export interface HighlightToken {
  content: string;
  color?: string;
  italic?: boolean;
  bold?: boolean;
}

export interface HighlightResult {
  lang: string;
  lines: HighlightToken[][];
}

const SUPPORTED = new Set([
  'python', 'javascript', 'typescript', 'tsx', 'jsx', 'html', 'css', 'json',
  'yaml', 'bash', 'sql', 'markdown', 'go', 'rust', 'java', 'c', 'cpp', 'xml',
  'gdscript',
]);

const ALIASES: Record<string, string> = {
  py: 'python', python3: 'python',
  js: 'javascript', mjs: 'javascript', cjs: 'javascript', node: 'javascript',
  ts: 'typescript',
  sh: 'bash', shell: 'bash', zsh: 'bash', console: 'bash',
  'shell-session': 'bash', terminal: 'bash',
  yml: 'yaml',
  'c++': 'cpp', h: 'c', hpp: 'cpp', 'objective-c': 'c',
  text: '', txt: '', plain: '', plaintext: '',
};

export function resolveLanguage(raw?: string): string | null {
  if (!raw) return null;
  const name = raw.trim().toLowerCase();
  if (!name) return null;
  const mapped = Object.prototype.hasOwnProperty.call(ALIASES, name)
    ? ALIASES[name] : name;
  return mapped && SUPPORTED.has(mapped) ? mapped : null;
}

const MAX_HIGHLIGHT_CHARS = 100_000;
const CACHE_LIMIT = 40;

let highlighterPromise: Promise<HighlighterCore | null> | null = null;

function getHighlighter(): Promise<HighlighterCore | null> {
  if (highlighterPromise) return highlighterPromise;
  highlighterPromise = (async () => {
    try {
      const [{ createHighlighterCore }, { createJavaScriptRegexEngine },
        theme, ...langs] = await Promise.all([
        import('shiki/core'),
        import('shiki/engine/javascript'),
        import('@shikijs/themes/one-dark-pro'),
        import('@shikijs/langs/python'),
        import('@shikijs/langs/javascript'),
        import('@shikijs/langs/typescript'),
        import('@shikijs/langs/tsx'),
        import('@shikijs/langs/jsx'),
        import('@shikijs/langs/html'),
        import('@shikijs/langs/css'),
        import('@shikijs/langs/json'),
        import('@shikijs/langs/yaml'),
        import('@shikijs/langs/bash'),
        import('@shikijs/langs/sql'),
        import('@shikijs/langs/markdown'),
        import('@shikijs/langs/go'),
        import('@shikijs/langs/rust'),
        import('@shikijs/langs/java'),
        import('@shikijs/langs/c'),
        import('@shikijs/langs/cpp'),
        import('@shikijs/langs/xml'),
        import('@shikijs/langs/gdscript'),
      ]);
      return await createHighlighterCore({
        themes: [theme.default],
        langs: langs.map((mod) => mod.default),
        engine: createJavaScriptRegexEngine(),
      });
    } catch {
      highlighterPromise = null;
      return null;
    }
  })();
  return highlighterPromise;
}

const cache = new Map<string, HighlightResult>();

export async function highlightCode(code: string,
    rawLang?: string): Promise<HighlightResult | null> {
  const lang = resolveLanguage(rawLang);
  if (!lang || !code || code.length > MAX_HIGHLIGHT_CHARS) return null;
  const key = `${lang}:${code}`;
  const hit = cache.get(key);
  if (hit) {
    cache.delete(key);
    cache.set(key, hit);
    return hit;
  }
  try {
    const highlighter = await getHighlighter();
    if (!highlighter) return null;
    const tokens = highlighter.codeToTokens(code, {
      lang, theme: 'one-dark-pro',
    });
    const result: HighlightResult = {
      lang,
      lines: tokens.tokens.map((line) => line.map((token) => ({
        content: token.content,
        color: token.color,
        italic: !!((token.fontStyle ?? 0) & 2),
        bold: !!((token.fontStyle ?? 0) & 1),
      }))),
    };
    if (cache.size >= CACHE_LIMIT) {
      const oldest = cache.keys().next().value;
      if (oldest !== undefined) cache.delete(oldest);
    }
    cache.set(key, result);
    return result;
  } catch {
    return null;
  }
}
