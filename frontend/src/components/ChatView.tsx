import { memo, useCallback, useEffect, useRef, useState } from 'react';
import {
  cancelTask, createMedia, deleteConversation, fetchConversation,
  fetchGithubBranches, fetchGithubRepos, fetchMediaJob, sendChatMessage,
  sendChatMessageWithFile,
  type ChatThread, type ChatOptions, type ChatMessage,
  type GithubBranchInfo, type GithubRepoInfo,
} from '../api';
import {
  STATUS_LABELS, TERMINAL_MEDIA_STATUSES, type MediaJobInfo, type Task,
} from '../types';
import MediaCard from './MediaCard';
import PlanCard from './PlanCard';
import CopyButton from './CopyButton';
import Markdown from './Markdown';

interface Props {
  conversationId: string;
  onBack?: () => void;
  onDeleted: () => void;
}

const TEMPLATES = [
  {
    icon: '🎮',
    label: 'مشروع Godot جديد',
    text: 'أنشئ مشروع Godot 4 جديدًا كاملًا (project.godot ومشهد رئيسي) واطبع ملخص الملفات المنشأة، ثم شغّل godot --headless للتحقق أن المشروع يعمل.',
  },
  {
    icon: '🧊',
    label: 'مشهد Blender',
    text: 'أنشئ مشهد Blender عبر سكربت بايثون (bpy)، صدّره كملف .blend كامل واطبع مسار الملف وعدد الكائنات في المشهد.',
  },
  {
    icon: '🐍',
    label: 'تشغيل سكربت Python',
    text: 'اكتب ونفّذ سكربت بايثون يقوم بالتالي: ',
  },
  {
    icon: '📊',
    label: 'تحليل مستودع GitHub',
    text: 'حلّل المستودع المربوط: اطبع بنية المشروع والملفات الأساسية، وتقديرًا لجودة الكود مع أهم 3 ملاحظات للتحسين.',
  },
  {
    icon: '🛠️',
    label: 'إصلاح خطأ في مشروع',
    text: 'يوجد خطأ في المستودع المربوط: شغّل المشروع، اقرأ رسالة الخطأ، أصلح السبب الجذري، ثم أعد التشغيل للتحقق من نجاح الإصلاح واطبع ما غيّرته.',
  },
];

const ACTIVE_STATUSES: Task['status'][] = ['fast', 'queued', 'running', 'retry_wait', 'sandbox_wait'];

const MAX_LOG_CHARS = 20000;

function truncateLog(log: string): { shown: string; omitted: number } {
  if (log.length <= MAX_LOG_CHARS) return { shown: log, omitted: 0 };
  return { shown: log.slice(-MAX_LOG_CHARS), omitted: log.length - MAX_LOG_CHARS };
}

const FILE_ICONS: [RegExp, string][] = [
  [/\.(png|jpe?g|gif|webp|bmp|svg)$/i, '🖼'],
  [/\.(mp4|webm|mov|avi|mkv)$/i, '🎬'],
  [/\.(mp3|wav|ogg|m4a)$/i, '🎵'],
  [/\.(zip|tar|gz|7z|rar)$/i, '🗜'],
  [/\.(py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|sh|bash)$/i, '📜'],
  [/\.(blend|glb|gltf|obj|fbx|stl)$/i, '🧊'],
  [/\.(md|txt|json|ya?ml|toml|ini|cfg|csv)$/i, '📄'],
];

function fileIcon(filename: string): string {
  for (const [pattern, icon] of FILE_ICONS) {
    if (pattern.test(filename)) return icon;
  }
  return '📄';
}

function formatTime(ts?: number | null): string {
  if (!ts) return '';
  try {
    return new Date(ts * 1000).toLocaleTimeString('ar', { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

const AssistantReply = memo(function AssistantReply({ task, liveText, onDone, createdAt, onCompose }: {
  task: Task; liveText?: string; onDone: () => void; createdAt?: number;
  onCompose?: (text: string) => void;
}) {
  const active = ACTIVE_STATUSES.includes(task.status);
  const [cancelling, setCancelling] = useState(false);
  const [showOutput, setShowOutput] = useState(false);
  const [showFullOutput, setShowFullOutput] = useState(false);
  const [showAttempts, setShowAttempts] = useState(false);
  const partialBox = useRef<HTMLDivElement>(null);
  const partialSticky = useRef(true);
  const partialOutput = task.sandbox_job?.partial_output;

  useEffect(() => {
    const el = partialBox.current;
    if (!el || !partialSticky.current) return;
    el.scrollTop = el.scrollHeight;
  }, [partialOutput]);
  const attempts = task.sandbox_attempts ?? [];
  const failedAttempts = attempts.filter((a) => a.status === 'failed');
  const retrying = active && task.attempt_count > 0;

  const cancel = async () => {
    if (cancelling) return;
    setCancelling(true);
    try {
      await cancelTask(task.id);
      onDone();
    } catch {
      onDone();
    } finally {
      setCancelling(false);
    }
  };

  return (
    <div className="chat-bubble assistant">
      <div className="chat-bubble-head">
        <span className="chat-role">المساعد</span>
        <span className={`status-chip status-${task.status}`}>{STATUS_LABELS[task.status]}</span>
        {task.executor && <span className="chat-executor">{task.executor}</span>}
        {createdAt ? <span className="chat-time">{formatTime(createdAt)}</span> : null}
      </div>

      {active && task.sandbox_job?.partial_output && (
        <div className="chat-partial-wrap">
          <div className="result-box mono chat-partial" ref={partialBox}
            onScroll={() => {
              const el = partialBox.current;
              if (!el) return;
              partialSticky.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
            }}>
            {truncateLog(task.sandbox_job.partial_output).shown}
          </div>
          <div className="chat-toggle-row">
            <CopyButton text={task.sandbox_job.partial_output} compact label="نسخ المخرجات" />
          </div>
        </div>
      )}
      {retrying && (
        <div className="retry-banner">
          🔁 المحاولة {task.attempt_count + 1}/{task.max_attempts} — فشل السكربت وأُعيد إرسال الخطأ إلى النموذج لكتابة سكربت مُصحّح
        </div>
      )}
      {active && (
        <div className="chat-typing"><span /><span /><span /></div>
      )}

      {(liveText || task.result) && (
        <div className="chat-reply-text">
          <Markdown text={liveText || task.result || ''} />
        </div>
      )}
      {task.error && (task.error.length > 400 ? (
        <details className="result-box error-box">
          <summary className="error-summary">{task.error.split('\n')[0]}</summary>
          <div className="error-detail">{task.error}</div>
          <div className="error-copy-row">
            <CopyButton text={task.error} compact label="نسخ الخطأ" />
          </div>
        </details>
      ) : (
        <div className="result-box error-box">
          {task.error}
          <div className="error-copy-row">
            <CopyButton text={task.error} compact label="نسخ الخطأ" />
          </div>
        </div>
      ))}

      {task.plan_id && (
        <PlanCard taskId={task.id} planId={task.plan_id} onChanged={onDone} />
      )}

      {failedAttempts.length > 0 && (
        <div className="chat-sandbox">
          <button className="chat-toggle" onClick={() => setShowAttempts(!showAttempts)}>
            {showAttempts ? '▾' : '▸'} المحاولات السابقة الفاشلة ({failedAttempts.length})
          </button>
          {showAttempts && failedAttempts.map((attempt, i) => (
            <div className="attempt-box" key={attempt.id}>
              <div className="attempt-head">المحاولة {i + 1} — رمز الخروج {attempt.exit_code ?? '—'}</div>
              {attempt.error && <div className="result-box mono">{attempt.error}</div>}
              {attempt.script_tail && (
                <details className="attempt-script">
                  <summary>السكربت الذي فشل</summary>
                  <div className="result-box mono">{attempt.script_tail}</div>
                </details>
              )}
            </div>
          ))}
        </div>
      )}

      {task.sandbox_job && task.sandbox_job.output && (
        <div className="chat-sandbox">
          <div className="chat-toggle-row">
            <button className="chat-toggle" onClick={() => setShowOutput(!showOutput)}>
              {showOutput ? '▾' : '▸'} مخرجات بيئة التنفيذ (رمز {task.sandbox_job.exit_code ?? '—'})
            </button>
            <CopyButton text={task.sandbox_job.output} compact label="نسخ السجل" />
          </div>
          {showOutput && (() => {
            const log = truncateLog(task.sandbox_job.output);
            return (
              <>
                <div className="result-box mono">{log.shown}</div>
                {log.omitted > 0 && (
                  <button type="button" className="chat-toggle log-expand"
                    onClick={() => setShowFullOutput(!showFullOutput)}>
                    {showFullOutput ? '▾' : '▸'} {log.omitted.toLocaleString('ar')} حرف أُخفي — عرض السجل كاملاً
                  </button>
                )}
                {log.omitted > 0 && showFullOutput && (
                  <div className="result-box mono">{task.sandbox_job.output}</div>
                )}
              </>
            );
          })()}
        </div>
      )}

      <div className="chat-actions">
        {!active && task.result && (
          <CopyButton text={task.result} compact label="نسخ الرد" />
        )}
        {!active && task.error && onCompose && (
          <button type="button" className="chat-action-btn"
            onClick={() => onCompose(task.prompt)} title="تعبئة الطلب الأصلي في صندوق الكتابة">
            ↻ إعادة المحاولة
          </button>
        )}
        {!active && task.result && onCompose && (
          <button type="button" className="chat-action-btn"
            onClick={() => onCompose(task.result ?? '')} title="استخدام الرد كتوجيه جديد">
            ✎ استخدام كتوجيه جديد
          </button>
        )}
      </div>

      <div className="chat-links">
        {(task.sandbox_files ?? []).map((f) => (
          <a className="link-chip file-chip" key={f.id}
            href={`/api/files/${f.id}/download`} download={f.filename}>
            ⬇️ {fileIcon(f.filename)} {f.filename} ({Math.max(1, Math.ceil(f.size / 1024))} ك.ب)
          </a>
        ))}
        {task.drive_link && (
          <a className="link-chip" href={task.drive_link} target="_blank" rel="noreferrer">☁️ Drive ↗</a>
        )}
        {task.github_link && (
          <a className="link-chip" href={task.github_link} target="_blank" rel="noreferrer">GitHub ↗</a>
        )}
        {task.drive_artifacts.map((artifact) => (
          <a className="link-chip" key={artifact.id} href={artifact.webViewLink} target="_blank" rel="noreferrer">
            📎 {artifact.name} ↗
          </a>
        ))}
        {active && (
          <button className="chat-cancel" onClick={cancel} disabled={cancelling}>
            {cancelling ? '…' : 'إلغاء'}
          </button>
        )}
      </div>
    </div>
  );
});

/** One conversation turn (user bubble + assistant reply). Memoized with a
 * content-aware comparator so the 5s polling refresh — which recreates all
 * message objects — only re-renders turns whose visible content actually
 * changed (status, result, error, sandbox output/files, live text). */
const MessageTurn = memo(function MessageTurn({ message, liveText, onDone, onCompose }: {
  message: ChatMessage; liveText?: string; onDone: () => void; onCompose: (text: string) => void;
}) {
  return (
    <div className="chat-turn">
      <div className="chat-bubble user">
        <div className="chat-bubble-head">
          <span className="chat-role">أنت</span>
          {message.created_at ? <span className="chat-time">{formatTime(message.created_at)}</span> : null}
        </div>
        <div className="chat-user-text">{message.text}</div>
      </div>
      {message.task ? (
        <AssistantReply task={message.task} liveText={liveText}
          onDone={onDone} createdAt={message.created_at} onCompose={onCompose} />
      ) : (
        <div className="chat-bubble assistant">
          <div className="chat-bubble-head"><span className="chat-role">المساعد</span></div>
          <div className="chat-typing"><span /><span /><span /></div>
        </div>
      )}
    </div>
  );
}, (prev, next) =>
  prev.message.id === next.message.id
  && prev.message.text === next.message.text
  && prev.message.task_status === next.message.task_status
  && prev.message.task?.updated_at === next.message.task?.updated_at
  && (prev.message.task?.result ?? '') === (next.message.task?.result ?? '')
  && (prev.message.task?.error ?? '') === (next.message.task?.error ?? '')
  && (prev.message.task?.sandbox_job?.partial_output?.length ?? 0)
    === (next.message.task?.sandbox_job?.partial_output?.length ?? 0)
  && (prev.message.task?.sandbox_job?.status ?? '') === (next.message.task?.sandbox_job?.status ?? '')
  && (prev.message.task?.sandbox_files?.length ?? 0) === (next.message.task?.sandbox_files?.length ?? 0)
  && (prev.message.task?.plan_id ?? '') === (next.message.task?.plan_id ?? '')
  && prev.liveText === next.liveText);

export default function ChatView({ conversationId, onBack, onDeleted }: Props) {
  const [thread, setThread] = useState<ChatThread | null>(null);
  const [live, setLive] = useState<Record<string, string>>({});
  const streams = useRef<Record<string, EventSource>>({});
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showOptions, setShowOptions] = useState(false);
  const [options, setOptions] = useState<ChatOptions>({ sandbox: false });
  const [repos, setRepos] = useState<GithubRepoInfo[] | null>(null);
  const [branches, setBranches] = useState<GithubBranchInfo[] | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const compose = useCallback((text: string) => {
    setInput(text);
    textareaRef.current?.focus();
  }, []);
  const drafts = useRef<Record<string, string>>({});
  const prevConv = useRef(conversationId);
  const inputRef = useRef(input);
  const [cancelling, setCancelling] = useState(false);

  useEffect(() => {
    inputRef.current = input;
  }, [input]);

  useEffect(() => {
    if (prevConv.current === conversationId) return;
    drafts.current[prevConv.current] = inputRef.current;
    prevConv.current = conversationId;
    setInput(drafts.current[conversationId] ?? '');
  }, [conversationId]);
  const [mediaMode, setMediaMode] = useState<'' | 'image' | 'video'>('');
  const [mediaAspect, setMediaAspect] = useState('16:9');
  const [mediaJobs, setMediaJobs] = useState<MediaJobInfo[]>([]);
  const scroller = useRef<HTMLDivElement>(null);
  const optionsInit = useRef(conversationId);
  const atBottomRef = useRef(true);
  const [showJump, setShowJump] = useState(false);
  const pendingText = useRef<Record<string, string>>({});
  const flushTimer = useRef<number | null>(null);

  const flushLive = useCallback(() => {
    if (flushTimer.current !== null) {
      window.clearTimeout(flushTimer.current);
      flushTimer.current = null;
    }
    const pending = pendingText.current;
    pendingText.current = {};
    if (Object.keys(pending).length === 0) return;
    setLive((prev) => {
      const next = { ...prev };
      for (const [id, chunk] of Object.entries(pending)) {
        next[id] = (next[id] || '') + chunk;
      }
      return next;
    });
  }, []);

  const scheduleFlush = useCallback(() => {
    if (flushTimer.current === null) {
      flushTimer.current = window.setTimeout(flushLive, 90);
    }
  }, [flushLive]);

  const scrollToBottom = useCallback((smooth = false) => {
    const el = scroller.current;
    if (!el) return;
    if (smooth) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    else el.scrollTop = el.scrollHeight;
  }, []);

  const handleScroll = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 90;
    atBottomRef.current = near;
    setShowJump(!near);
  }, []);

  useEffect(() => {
    optionsInit.current = conversationId;
    setThread(null);
    setError(null);
    Object.values(streams.current).forEach((es) => es.close());
    streams.current = {};
    flushLive();
    pendingText.current = {};
    setLive({});
    setMediaJobs([]);
    setMediaMode('');
    atBottomRef.current = true;
    setShowJump(false);
  }, [conversationId, flushLive]);

  useEffect(() => () => {
    Object.values(streams.current).forEach((es) => es.close());
    if (flushTimer.current !== null) window.clearTimeout(flushTimer.current);
  }, [flushLive]);

  const openStream = (messageId: string, taskId: string) => {
    if (streams.current[taskId]) return;
    const es = new EventSource(
      `/api/conversations/${conversationId}/messages/${messageId}/stream`,
    );
    streams.current[taskId] = es;
    es.addEventListener('partial', (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as { text: string };
        pendingText.current[taskId] = (pendingText.current[taskId] || '') + data.text;
        scheduleFlush();
      } catch {
        /* ignore malformed chunk */
      }
    });
    es.addEventListener('done', () => {
      es.close();
      delete streams.current[taskId];
      flushLive();
      refresh().then(() => {
        setLive((prev) => {
          const next = { ...prev };
          delete next[taskId];
          return next;
        });
      });
    });
    es.onerror = () => {
      es.close();
      delete streams.current[taskId];
      flushLive();
    };
  };

  const refresh = useCallback(async () => {
    try {
      const data = await fetchConversation(conversationId);
      setThread(data);
      setError(null);
      if (optionsInit.current === conversationId && data.messages.length > 0) {
        optionsInit.current = '';
        const tasks = data.messages.map((m) => m.task).filter(Boolean) as Task[];
        const last = tasks[tasks.length - 1];
        if (last) {
          setOptions({
            github_repo: last.github_repo || '',
            github_branch: last.github_branch || '',
            github_write_path: last.github_write_path || '',
            github_read_paths: last.github_read_paths || [],
            sandbox: last.sandbox,
          });
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'تعذّر تحميل المحادثة');
    }
  }, [conversationId]);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  }, [conversationId, refresh]);

  const liveSignature = Object.values(live).map((s) => s.length).join(',');

  useEffect(() => {
    if (atBottomRef.current) scrollToBottom();
  }, [thread?.messages.length, thread?.messages[thread.messages.length - 1]?.task_status,
    liveSignature, scrollToBottom]);

  const refreshMediaJobs = async () => {
    const pending = mediaJobs.filter((j) => !TERMINAL_MEDIA_STATUSES.includes(j.status));
    for (const job of pending) {
      try {
        const fresh = await fetchMediaJob(conversationId, job.id);
        setMediaJobs((prev) => prev.map((j) => (j.id === fresh.id ? fresh : j)));
      } catch {
        /* transient; next tick retries */
      }
    }
  };

  useEffect(() => {
    const pending = mediaJobs.some((j) => !TERMINAL_MEDIA_STATUSES.includes(j.status));
    if (!pending) return;
    const timer = setInterval(refreshMediaJobs, 3000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId, mediaJobs.length, mediaJobs.map((j) => j.status).join(',')]);

  const loadRepos = async () => {
    if (repos) return;
    try {
      setRepos(await fetchGithubRepos());
    } catch {
      setRepos([]);
    }
  };

  const loadBranches = async (repo: string) => {
    setBranches(null);
    if (!repo) return;
    try {
      setBranches(await fetchGithubBranches(repo));
    } catch {
      setBranches([]);
    }
  };

  const send = async () => {
    const text = input.trim();
    if (!text || sending) return;
    setSending(true);
    setError(null);
    if (mediaMode) {
      try {
        const job = await createMedia(conversationId, {
          mediaType: mediaMode,
          prompt: text,
          aspectRatio: mediaAspect,
          idempotencyKey: crypto.randomUUID(),
        });
        setMediaJobs((prev) => [...prev, job]);
        setInput('');
      } catch (err) {
        setError(err instanceof Error ? err.message : 'فشل إنشاء مهمة الوسائط');
      } finally {
        setSending(false);
      }
      return;
    }
    try {
      let data: { message_id: string; task: Task };
      const requestId = crypto.randomUUID();
      if (file) {
        data = await sendChatMessageWithFile(conversationId, text, file, { request_id: requestId });
      } else {
        data = await sendChatMessage(conversationId, text, {
          github_repo: options.github_repo || undefined,
          github_branch: options.github_branch || undefined,
          github_read_paths: options.github_read_paths || undefined,
          github_write_path: options.github_write_path || undefined,
          sandbox: options.sandbox ?? false,
          model_mode: options.model_mode || 'auto',
          execution_mode: options.execution_mode || 'auto',
          request_id: requestId,
        });
      }
      setInput('');
      setFile(null);
      if (fileInput.current) fileInput.current.value = '';
      const t = data.task;
      if (t && !t.sandbox && ['fast', 'queued', 'running'].includes(t.status)) {
        openStream(data.message_id, t.id);
      }
      await refresh();
      atBottomRef.current = true;
      setShowJump(false);
      scrollToBottom();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'فشل إرسال الرسالة');
    } finally {
      setSending(false);
    }
  };

  const remove = async () => {
    try {
      await deleteConversation(conversationId);
    } catch {
      /* already gone */
    }
    onDeleted();
  };

  const messages = thread?.messages ?? [];
  const active = messages.some((m) => m.task && ACTIVE_STATUSES.includes(m.task.status));
  const activeTask = (() => {
    for (let idx = messages.length - 1; idx >= 0; idx -= 1) {
      const t = messages[idx].task;
      if (t && ACTIVE_STATUSES.includes(t.status)) return t;
    }
    return null;
  })();

  const stopGeneration = async () => {
    if (!activeTask || cancelling) return;
    setCancelling(true);
    try {
      await cancelTask(activeTask.id);
    } catch {
      /* surfaced by the next refresh */
    } finally {
      setCancelling(false);
      refresh();
    }
  };

  return (
    <div className="chat-view">
      <div className="chat-header">
        {onBack && <button className="icon-btn" onClick={onBack} title="رجوع" aria-label="رجوع إلى قائمة المحادثات">→</button>}
        <div className="chat-header-main">
          <div className="chat-title">{thread?.title || 'محادثة'}</div>
          <div className="chat-subtitle" role="status" aria-live="polite">{active ? '⏳ جارٍ التنفيذ…' : `${messages.length} رسالة`}</div>
        </div>
        <button className="icon-btn" onClick={remove} title="حذف المحادثة" aria-label="حذف المحادثة">🗑</button>
      </div>

      <div className="chat-messages" ref={scroller} onScroll={handleScroll}>
        {messages.length === 0 && !thread && (
          <div className="chat-loading"><span className="chat-spinner" /> جارٍ التحميل…</div>
        )}
        {messages.length === 0 && thread && (
          <div className="chat-welcome">
            <div className="chat-welcome-icon">💬</div>
            <p>ابدأ المحادثة — اكتب طلبك في الصندوق بالأسفل 👇</p>
          </div>
        )}
        <div className="chat-stream">
          {messages.map((message) => (
            <MessageTurn key={message.id} message={message}
              liveText={message.task ? live[message.task.id] : undefined}
              onDone={refresh} onCompose={compose} />
          ))}
        </div>
        {showJump && messages.length > 0 && (
          <button className="chat-jump" onClick={() => {
            atBottomRef.current = true;
            setShowJump(false);
            scrollToBottom(true);
          }}>
            ↓ انتقل إلى الأحدث
          </button>
        )}
      </div>

      {error && <div className="banner error">{error}</div>}

      <div className="chat-composer">
        {messages.length === 0 && (
          <div className="chat-templates">
            {TEMPLATES.map((template) => (
              <button className="template-chip" key={template.label}
                onClick={() => setInput(template.text)}>
                {template.icon} {template.label}
              </button>
            ))}
          </div>
        )}
        <details className="github-box chat-options" open={showOptions}
          onToggle={(e) => {
            const open = (e.target as HTMLDetailsElement).open;
            setShowOptions(open);
            if (open) loadRepos();
          }}>
          <summary>⚙️ خيارات التنفيذ{options.github_repo ? ` — ${options.github_repo}` : ''}{options.sandbox ? ' — بيئة معزولة' : ''}</summary>
          {repos !== null && repos.length > 0 && (
            <div className="github-fields">
              <select value={options.github_repo || ''} onChange={(e) => {
                const repo = e.target.value;
                setOptions((prev) => ({ ...prev, github_repo: repo, github_branch: '' }));
                loadBranches(repo);
              }}>
                <option value="">— بدون مستودع GitHub —</option>
                {repos.map((repo) => (
                  <option key={repo.full_name} value={repo.full_name}>
                    {repo.full_name}{repo.private ? ' (خاص)' : ''}
                  </option>
                ))}
              </select>
              {options.github_repo && (
                <select value={options.github_branch || ''} onChange={(e) => setOptions((prev) => ({ ...prev, github_branch: e.target.value }))}>
                  <option value="">— الفرع الافتراضي —</option>
                  {(branches ?? []).map((branch) => (
                    <option key={branch.name} value={branch.name}>{branch.name}</option>
                  ))}
                </select>
              )}
              {options.github_repo && (
                <input dir="ltr" placeholder="مسار رفع النتيجة (اختياري) — out/result.md"
                  value={options.github_write_path || ''}
                  onChange={(e) => setOptions((prev) => ({ ...prev, github_write_path: e.target.value }))} />
              )}
              <label className="check-row">
                <input type="checkbox" checked={!!options.sandbox}
                  onChange={(e) => setOptions((prev) => ({ ...prev, sandbox: e.target.checked }))} />
                تنفيذ في بيئة معزولة (سكربت على عامل بيئة التنفيذ)
              </label>
              <div className="github-fields controls-row">
                <label className="control-field">
                  <span className="muted-text">النموذج</span>
                  <select value={options.model_mode || 'auto'}
                    onChange={(e) => setOptions((prev) => ({ ...prev, model_mode: e.target.value }))}>
                    <option value="auto">تلقائي</option>
                    <option value="gemini">Gemini</option>
                    <option value="cloudflare">Cloudflare</option>
                    <option value="openrouter">OpenRouter</option>
                    <option value="custom">نموذج مخصص</option>
                  </select>
                </label>
                <label className="control-field">
                  <span className="muted-text">وضع التنفيذ</span>
                  <select value={options.execution_mode || 'auto'}
                    onChange={(e) => setOptions((prev) => ({ ...prev, execution_mode: e.target.value }))}>
                    <option value="auto">تلقائي</option>
                    <option value="ai_only">ذكاء اصطناعي فقط</option>
                    <option value="explain_only">شرح فقط</option>
                    <option value="sandbox">استخدام بيئة التنفيذ</option>
                    <option value="validate">تحقق داخل البيئة</option>
                  </select>
                </label>
              </div>
            </div>
          )}
        </details>
        {mediaJobs.length > 0 && (
          <div className="media-strip">
            {mediaJobs.map((job) => (
              <MediaCard key={job.id} conversationId={conversationId} job={job}
                onChanged={(fresh) => setMediaJobs((prev) => prev.map((j) => (j.id === fresh.id ? fresh : j)))} />
            ))}
          </div>
        )}
        {file && <p className="muted-text">📎 {file.name} ({Math.ceil(file.size / 1024)} ك.ب) <button className="link-button" onClick={() => { setFile(null); if (fileInput.current) fileInput.current.value = ''; }}>إزالة ✕</button></p>}
        <div className="media-mode-row">
          <label className={`media-mode-chip ${mediaMode === '' ? 'on' : ''}`}>
            <input type="radio" name="media-mode" checked={mediaMode === ''}
              onChange={() => setMediaMode('')} hidden />
            💬 محادثة
          </label>
          <label className={`media-mode-chip ${mediaMode === 'image' ? 'on' : ''}`}>
            <input type="radio" name="media-mode" checked={mediaMode === 'image'}
              onChange={() => setMediaMode('image')} hidden />
            🖼 توليد صورة
          </label>
          <label className={`media-mode-chip ${mediaMode === 'video' ? 'on' : ''}`}>
            <input type="radio" name="media-mode" checked={mediaMode === 'video'}
              onChange={() => setMediaMode('video')} hidden />
            🎬 توليد فيديو
          </label>
          {mediaMode !== '' && (
            <select value={mediaAspect} onChange={(e) => setMediaAspect(e.target.value)}
              className="media-aspect" title="نسبة الأبعاد">
              <option value="16:9">16:9</option>
              <option value="1:1">1:1</option>
              <option value="9:16">9:16</option>
              <option value="4:3">4:3</option>
            </select>
          )}
        </div>
        <div className="chat-input-row">
          <button className="attach-btn" title="إرفاق ملف" aria-label="إرفاق ملف" onClick={() => fileInput.current?.click()} disabled={sending}>📎</button>
          <input ref={fileInput} type="file" hidden onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <textarea
            ref={textareaRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }}
            placeholder="اكتب رسالتك…"
            rows={1}
            maxLength={8000}
            disabled={sending}
          />
          {activeTask && (
            <button type="button" className="chat-stop" onClick={stopGeneration}
              disabled={cancelling} title="إيقاف التنفيذ الجاري">
              {cancelling ? '…' : '⏹ إيقاف'}
            </button>
          )}
          <button className="primary-btn chat-send" onClick={send} disabled={sending || !input.trim()}>
            {sending ? '… يرسل' : mediaMode ? 'توليد ✨' : 'إرسال ➤'}
          </button>
        </div>
      </div>
    </div>
  );
}
