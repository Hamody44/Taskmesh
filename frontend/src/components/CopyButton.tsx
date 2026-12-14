import { useEffect, useRef, useState } from 'react';
import { copyText } from '../lib/clipboard';

interface Props {
  text: string;
  label?: string;
  compact?: boolean;
  className?: string;
}

/** One-click copy button. Shows نسخ / تم النسخ / فشل النسخ and returns to
 * the idle label after a short delay. Copies only the exact text given —
 * never surrounding UI, Markdown fences, or metadata. A native <button>
 * keeps it keyboard-reachable (Tab + Enter/Space) and screen-reader
 * friendly via aria-label. Always visible (no hover-only behavior). */
export default function CopyButton({ text, label, compact, className }: Props) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle');
  const timer = useRef<number | null>(null);

  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);

  const onCopy = async () => {
    const ok = await copyText(text);
    setState(ok ? 'copied' : 'failed');
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState('idle'), 2000);
  };

  const text2 = state === 'copied' ? 'تم النسخ'
    : state === 'failed' ? 'فشل النسخ'
      : (label ?? 'نسخ');

  return (
    <button
      type="button"
      className={`copy-btn ${compact ? 'copy-btn-compact' : ''} ${state !== 'idle' ? `copy-${state}` : ''} ${className ?? ''}`}
      onClick={onCopy}
      aria-label={`${text2}${label && label !== text2 ? ` — ${label}` : ''}`}
    >
      {state === 'copied' ? '✓ ' : state === 'failed' ? '✕ ' : '⧉ '}{text2}
    </button>
  );
}
