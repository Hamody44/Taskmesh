import { useRef, useState } from 'react';
import { cancelTask, fetchTask, replyToTask, uploadArtifact } from '../api';
import {
  DRIVE_STATUS_LABELS,
  EXECUTOR_LABELS,
  GITHUB_STATUS_LABELS,
  STATUS_LABELS,
  type Task,
} from '../types';

interface Props {
  task: Task;
  onChanged: (task: Task) => void;
  onClose: () => void;
}

function fmt(iso: string | null): string {
  if (!iso) return '—';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('ar');
}

const JOB_LABELS: Record<string, string> = {
  queued: 'بانتظار العامل',
  running: 'السكربت يعمل الآن',
  completed: 'انتهى التنفيذ بنجاح',
  failed: 'فشل التنفيذ',
  cancelled: 'أُلغي التنفيذ',
};

function SandboxScreen({ task }: { task: Task }) {
  const job = task.sandbox_job;
  const writing = !job && ['queued', 'running'].includes(task.status);
  return (
    <>
      <div className="section-label">شاشة التنفيذ (بيئة معزولة)</div>
      <div className="sandbox-screen" dir="ltr">
        <div className="sandbox-bar">
          <span className={`sandbox-dot ${job ? `job-${job.status}` : 'job-queued'}`} />
          <span>{job ? JOB_LABELS[job.status] ?? job.status : writing ? 'النموذج يكتب السكربت…' : 'لا يوجد سكربت'}</span>
          {job && <span className="sandbox-meta">محاولة {job.attempt_count}/{job.max_attempts}{job.exit_code !== null ? ` · exit ${job.exit_code}` : ''}</span>}
        </div>
        {job && (
          <>
            <div className="sandbox-label">$ script.py</div>
            <pre className="sandbox-pre">{job.script}</pre>
            <div className="sandbox-label">$ python3 script.py</div>
            <pre className={`sandbox-pre${job.status === 'failed' ? ' sandbox-err' : ''}`}>
              {job.output || ''}
              {job.error && `\n${job.error}`}
              {job.status === 'running' && <span className="sandbox-cursor">▍</span>}
            </pre>
          </>
        )}
      </div>
    </>
  );
}

export default function TaskDetails({ task, onChanged, onClose }: Props) {
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [replyText, setReplyText] = useState('');
  const [replying, setReplying] = useState(false);
  const [replyNote, setReplyNote] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelNote, setCancelNote] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = async () => {
    try {
      onChanged(await fetchTask(task.id));
    } catch {
      /* details refresh failures are non-fatal */
    }
  };

  const onReply = async (event: React.FormEvent) => {
    event.preventDefault();
    const message = replyText.trim();
    if (!message || replying) return;
    setReplying(true);
    setReplyNote(null);
    try {
      await replyToTask(task.id, message);
      setReplyText('');
      setReplyNote('أُرسلت المتابعة إلى الطابور؛ ستظهر كمهمة جديدة مرتبطة بهذه المهمة.');
      await refresh();
    } catch (err) {
      setReplyNote(err instanceof Error ? err.message : 'فشل إرسال المتابعة');
    } finally {
      setReplying(false);
    }
  };

  const onUpload = async (file: File) => {
    setUploading(true);
    setUploadError(null);
    try {
      await uploadArtifact(task.id, file);
      await refresh();
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : 'فشل رفع الملف');
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = '';
    }
  };

  const onCancel = async () => {
    if (cancelling) return;
    setCancelling(true);
    setCancelNote(null);
    try {
      onChanged(await cancelTask(task.id));
    } catch (err) {
      setCancelNote(err instanceof Error ? err.message : 'فشل إلغاء المهمة');
    } finally {
      setCancelling(false);
    }
  };

  const cancellable = ['queued', 'retry_wait', 'sandbox_wait'].includes(task.status);

  const timeline = [
    { key: 'created', label: 'أُنشئت المهمة', at: task.created_at },
    { key: 'started', label: 'بدأ التنفيذ', at: task.started_at, pending: !task.started_at },
    task.status === 'retry_wait'
      ? { key: 'retry', label: 'بانتظار إعادة المحاولة', at: task.next_attempt_at, pending: true }
      : { key: 'done', label: task.status === 'failed' ? 'فشلت المهمة' : 'اكتملت', at: task.completed_at, pending: !task.completed_at },
  ];

  return (
    <div className="task-details" role="dialog" aria-label="تفاصيل المهمة">
      <div className="detail-head">
        <span className={`status-chip status-${task.status}`}>{STATUS_LABELS[task.status]}</span>
        <span className="task-title">{(task.prompt || '').split('\n', 1)[0].trim() || 'مهمة'}</span>
        <button className="icon-btn" onClick={onClose} title="إغلاق">✕</button>
      </div>

      <div className="detail-grid">
        <div className="meta-item">
          <div className="meta-label">المعرّف</div>
          <div className="meta-value mono">{task.id.slice(0, 8)}…</div>
        </div>
        <div className="meta-item">
          <div className="meta-label">المنفّذ</div>
          <div className="meta-value">
            {task.executor ? EXECUTOR_LABELS[task.executor] ?? task.executor : '—'}
            {task.recommended_executor && task.recommended_executor !== task.executor && (
              <span className="muted-text"> (اقتراح: {EXECUTOR_LABELS[task.recommended_executor]})</span>
            )}
          </div>
        </div>
        <div className="meta-item">
          <div className="meta-label">المحاولات</div>
          <div className="meta-value">{task.attempt_count} / {task.max_attempts}</div>
        </div>
        <div className="meta-item">
          <div className="meta-label">الإنشاء</div>
          <div className="meta-value">{fmt(task.created_at)}</div>
        </div>
      </div>

      <div className="timeline">
        {timeline.map((item) => (
          <div
            key={item.key}
            className={`timeline-item${item.at ? ' done' : item.pending ? ' current' : ''}`}
          >
            <div className="t-title">{item.label}</div>
            <div className="t-time">{fmt(item.at)}</div>
          </div>
        ))}
      </div>

      {task.parent_task_id && (
        <p className="muted-text">متابعة للمهمة {task.parent_task_id.slice(0, 8)}…</p>
      )}

      <div className="section-label">الطلب</div>
      <div className="result-box">{task.prompt}</div>

      {task.sandbox && <SandboxScreen task={task} />}

      {task.result && !task.sandbox_job && (
        <>
          <div className="section-label">النتيجة</div>
          <div className="result-box">{task.result}</div>
        </>
      )}

      {task.error && (
        <>
          <div className="section-label">الخطأ / إعادة المحاولة</div>
          <div className="result-box error-box">{task.error}</div>
          {task.next_attempt_at && (
            <p className="muted-text">إعادة المحاولة المجدولة: {fmt(task.next_attempt_at)}</p>
          )}
        </>
      )}

      <div className="section-label">Drive</div>
      <p className="muted-text">
        {DRIVE_STATUS_LABELS[task.drive_status] ?? task.drive_status}{' '}
        {task.drive_link && (
          <a className="link-chip" href={task.drive_link} target="_blank" rel="noreferrer">
            فتح الملف ↗
          </a>
        )}
      </p>
      {task.drive_error && <div className="result-box error-box">{task.drive_error}</div>}

      <div className="section-label">ملفات مرفوعة</div>
      {task.drive_artifacts.length === 0 && <p className="muted-text">لا توجد ملفات مرفوعة.</p>}
      {task.drive_artifacts.map((artifact) => (
        <div className="artifact-row" key={artifact.id}>
          <a href={artifact.webViewLink} target="_blank" rel="noreferrer">
            {artifact.name} ↗
          </a>
        </div>
      ))}
      <div className="form-row">
        <button className="attach-btn" onClick={() => fileInput.current?.click()} disabled={uploading}>
          📎 رفع ملف إلى Drive
        </button>
        <input
          ref={fileInput}
          type="file"
          hidden
          disabled={uploading}
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) onUpload(file);
          }}
        />
        {uploading && <span className="muted-text">جارٍ الرفع…</span>}
      </div>
      {uploadError && <p className="form-error">{uploadError}</p>}

      {task.github_repo && (
        <>
          <div className="section-label">GitHub ({task.github_repo})</div>
          <p className="muted-text">
            {task.github_write_path
              ? GITHUB_STATUS_LABELS[task.github_status] ?? task.github_status
              : 'قراءة سياق فقط (لا يوجد مسار رفع)'}
            {task.github_link && (
              <a className="link-chip" href={task.github_link} target="_blank" rel="noreferrer">
                عرض الالتزام ↗
              </a>
            )}
          </p>
          {task.github_error && <div className="result-box error-box">{task.github_error}</div>}
        </>
      )}

      <div className="section-label">متابعة هذه المهمة</div>
      <form className="reply-form" onSubmit={onReply}>
        <textarea
          value={replyText}
          onChange={(event) => setReplyText(event.target.value)}
          placeholder="اكتب طلب متابعة: تصحيح، توسيع، أو أي شيء متعلق بهذه المهمة…"
          rows={2}
          maxLength={8000}
        />
        <button type="submit" className="primary-btn" disabled={replying || !replyText.trim()}>
          {replying ? '…' : 'إرسال'}
        </button>
      </form>
      {replyNote && <p className="muted-text">{replyNote}</p>}

      <div className="form-row" style={{ marginTop: 14 }}>
        <button className="ghost-btn" onClick={refresh}>تحديث</button>
        {cancellable && (
          <button className="danger-btn" onClick={onCancel} disabled={cancelling}>
            {cancelling ? 'جارٍ الإلغاء…' : 'إلغاء المهمة'}
          </button>
        )}
      </div>
      {cancelNote && <p className="form-error">{cancelNote}</p>}
    </div>
  );
}
