import { useRef, useState } from 'react';
import { fetchTask, replyToTask, uploadArtifact } from '../api';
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

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="detail-row">
      <span className="detail-label">{label}</span>
      <span className="detail-value">{children}</span>
    </div>
  );
}

export default function TaskDetails({ task, onChanged, onClose }: Props) {
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [replyText, setReplyText] = useState('');
  const [replying, setReplying] = useState(false);
  const [replyNote, setReplyNote] = useState<string | null>(null);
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

  return (
    <div className="task-details" role="dialog" aria-label="تفاصيل المهمة">
      <div className="details-head">
        <h3>تفاصيل المهمة</h3>
        <button className="link-button" onClick={onClose}>
          إغلاق ✕
        </button>
      </div>

      <Row label="الحالة">
        <span className={`badge badge-${task.status}`}>{STATUS_LABELS[task.status]}</span>
      </Row>
      <Row label="المنفّذ">
        {task.executor ? EXECUTOR_LABELS[task.executor] ?? task.executor : '—'}
        {task.recommended_executor && task.recommended_executor !== task.executor && (
          <span className="muted"> (اقتراح المنسّق: {EXECUTOR_LABELS[task.recommended_executor]})</span>
        )}
      </Row>
      <Row label="المحاولات">
        {task.attempt_count} من {task.max_attempts}
      </Row>
      <Row label="وقت الإنشاء">{task.created_at ? new Date(task.created_at).toLocaleString('ar') : '—'}</Row>
      {task.parent_task_id && (
        <Row label="متابعة للمهمة">
          <span className="muted">{task.parent_task_id.slice(0, 8)}…</span>
        </Row>
      )}

      <div className="detail-block">
        <span className="detail-label">الطلب</span>
        <pre className="prompt-text">{task.prompt}</pre>
      </div>

      {task.result && (
        <div className="detail-block">
          <span className="detail-label">النتيجة</span>
          <pre className="result-text">{task.result}</pre>
        </div>
      )}

      {task.error && (
        <div className="detail-block">
          <span className="detail-label">معلومات الخطأ / إعادة المحاولة</span>
          <pre className="error-text">{task.error}</pre>
          {task.next_attempt_at && (
            <p className="muted">إعادة المحاولة المجدولة: {new Date(task.next_attempt_at).toLocaleString('ar')}</p>
          )}
        </div>
      )}

      <div className="detail-block">
        <span className="detail-label">حفظ النتيجة في Drive</span>
        <p>
          {DRIVE_STATUS_LABELS[task.drive_status] ?? task.drive_status}{' '}
          {task.drive_link && (
            <a href={task.drive_link} target="_blank" rel="noreferrer">
              فتح الملف ↗
            </a>
          )}
        </p>
        {task.drive_error && <pre className="error-text">{task.drive_error}</pre>}
      </div>

      <div className="detail-block">
        <span className="detail-label">ملفات مرفوعة</span>
        {task.drive_artifacts.length === 0 && <p className="muted">لا توجد ملفات مرفوعة.</p>}
        <ul className="artifact-list">
          {task.drive_artifacts.map((artifact) => (
            <li key={artifact.id}>
              <a href={artifact.webViewLink} target="_blank" rel="noreferrer">
                {artifact.name} ↗
              </a>
            </li>
          ))}
        </ul>
        <input
          ref={fileInput}
          type="file"
          disabled={uploading}
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) onUpload(file);
          }}
        />
        {uploading && <span className="muted"> جارٍ الرفع…</span>}
        {uploadError && <p className="form-note error">{uploadError}</p>}
      </div>

      {task.github_repo && (
        <div className="detail-block">
          <span className="detail-label">GitHub ({task.github_repo})</span>
          <p>
            {task.github_write_path
              ? GITHUB_STATUS_LABELS[task.github_status] ?? task.github_status
              : 'قراءة سياق فقط (لا يوجد مسار رفع)'}
            {task.github_link && (
              <a href={task.github_link} target="_blank" rel="noreferrer">
                عرض الالتزام ↗
              </a>
            )}
          </p>
          {task.github_error && <pre className="error-text">{task.github_error}</pre>}
        </div>
      )}

      <form className="reply-section" onSubmit={onReply}>
        <span className="detail-label">متابعة هذه المهمة</span>
        <textarea
          value={replyText}
          onChange={(event) => setReplyText(event.target.value)}
          placeholder="اكتب طلب متابعة: تصحيح، توسيع، أو أي شيء متعلق بهذه المهمة…"
          rows={3}
          maxLength={8000}
        />
        <button type="submit" disabled={replying || !replyText.trim()}>
          {replying ? 'جارٍ الإرسال…' : 'إرسال المتابعة'}
        </button>
        {replyNote && <p className="form-note">{replyNote}</p>}
      </form>

      <button className="secondary" onClick={refresh}>
        تحديث التفاصيل
      </button>
    </div>
  );
}
