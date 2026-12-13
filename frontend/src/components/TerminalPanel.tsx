import { useEffect, useRef, useState } from 'react';
import { fetchTerminalStatus, terminalDeleteSession, terminalExec, terminalNewSession } from '../api';

interface Line {
  kind: 'cmd' | 'out' | 'err' | 'info' | 'sys';
  text: string;
}

export default function TerminalPanel() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [cwd, setCwd] = useState('/work');
  const [lines, setLines] = useState<Line[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    fetchTerminalStatus()
      .then((s) => setEnabled(s.enabled))
      .catch(() => setEnabled(false));
  }, []);

  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [lines]);

  const push = (line: Line) => setLines((prev) => [...prev.slice(-500), line]);

  const run = async () => {
    const command = input.trim();
    if (!command || busy) return;
    setBusy(true);
    setInput('');
    push({ kind: 'cmd', text: command });
    try {
      const result = await terminalExec(sessionId, command);
      if (result.stdout) push({ kind: 'out', text: result.stdout.replace(/\n$/, '') });
      if (result.stderr) push({ kind: 'err', text: result.stderr.replace(/\n$/, '') });
      push({
        kind: 'info',
        text: `↳ رمز الخروج ${result.exit_code}${result.timed_out ? ' (انتهت المدة)' : ''} · ${Math.round(result.duration_ms / 100) / 10}s`,
      });
      setSessionId(result.session_id);
      setCwd(result.cwd || '/work');
    } catch (err) {
      push({ kind: 'sys', text: err instanceof Error ? err.message : 'فشل تنفيذ الأمر' });
      if (sessionId) {
        setSessionId(null);
        push({ kind: 'sys', text: 'انتهت صلاحية الجلسة — ستُنشأ جلسة جديدة مع الأمر التالي.' });
      }
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  const newSession = async () => {
    setBusy(true);
    try {
      if (sessionId) {
        try {
          await terminalDeleteSession(sessionId);
        } catch {
          /* session may already be gone; the new one matters */
        }
      }
      const { session_id } = await terminalNewSession();
      setSessionId(session_id);
      setCwd('/work');
      push({ kind: 'sys', text: `جلسة جديدة جاهزة (${session_id.slice(0, 8)}…)` });
    } catch (err) {
      push({ kind: 'sys', text: err instanceof Error ? err.message : 'تعذر إنشاء جلسة' });
      setSessionId(null);
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  if (enabled === null) {
    return <p className="muted-text">جارٍ التحقق من حالة الطرفية…</p>;
  }

  if (!enabled) {
    return (
      <div>
        <div className="banner error">الطرفية معطّلة — فعّلها بضبط ENABLE_INTERACTIVE_TERMINAL=true و SANDBOX_URL (و SANDBOX_TOKEN إن استخدمت رمزًا) على الخادم، ثم أعد النشر.</div>
        <p className="muted-text">
          تُنفَّذ الأوامر داخل خدمة ai-sandbox المتصلة بالخادم؛ الرمز يبقى على الخادم ولا يصل إلى المتصفح.
        </p>
      </div>
    );
  }

  return (
    <div className="terminal">
      <div className="terminal-bar">
        <span className="terminal-cwd" dir="ltr">sbx:{cwd}$</span>
        <span className="terminal-session" dir="ltr">{sessionId ? sessionId.slice(0, 8) + '…' : 'لا جلسة بعد'}</span>
        <button className="ghost-btn" onClick={newSession} disabled={busy}>جلسة جديدة</button>
        <button className="ghost-btn" onClick={() => setLines([])} disabled={busy}>تفريغ الشاشة</button>
      </div>
      <div className="terminal-screen" ref={scroller} dir="ltr">
        {lines.map((line, i) => (
          <div key={i} className={`terminal-line ${line.kind}`}>
            {line.kind === 'cmd' && <span className="prompt">sbx:{cwd}$ </span>}
            {line.text}
          </div>
        ))}
        {busy && <div className="terminal-line sys">…</div>}
      </div>
      <div className="terminal-input-row">
        <span className="prompt" dir="ltr">sbx:{cwd}$</span>
        <input
          ref={inputRef}
          dir="ltr"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') run(); }}
          placeholder="اكتب أمرًا واضغط Enter…"
          disabled={busy}
          autoComplete="off"
          spellCheck={false}
        />
        <button className="primary-btn" onClick={run} disabled={busy || !input.trim()}>
          {busy ? '…' : 'تنفيذ'}
        </button>
      </div>
    </div>
  );
}
