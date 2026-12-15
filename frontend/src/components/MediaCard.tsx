import { useState } from 'react';
import {
  cancelMediaJob, mediaArtifactUrl, retryMediaJob,
} from '../api';
import {
  MEDIA_STATUS_LABELS, TERMINAL_MEDIA_STATUSES, type MediaJobInfo,
} from '../types';

interface Props {
  conversationId: string;
  job: MediaJobInfo;
  onChanged: (job: MediaJobInfo) => void;
}

const ACTIVE_MEDIA_STATUSES = ['created', 'queued', 'submitted', 'processing', 'downloading', 'resumable'];

export default function MediaCard({ conversationId, job, onChanged }: Props) {
  const [busy, setBusy] = useState(false);
  const active = ACTIVE_MEDIA_STATUSES.includes(job.status);
  const completed = job.status === 'completed';
  const failed = job.status === 'failed' || job.status === 'expired';

  const cancel = async () => {
    if (busy) return;
    setBusy(true);
    try {
      onChanged(await cancelMediaJob(conversationId, job.id));
    } catch {
      /* best-effort */
    } finally {
      setBusy(false);
    }
  };

  const retry = async () => {
    if (busy) return;
    setBusy(true);
    try {
      onChanged(await retryMediaJob(conversationId, job.id));
    } catch {
      /* surfaced by the status refresh */
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`media-card media-${job.status}`}>
      <div className="media-card-head">
        <span className={`status-chip media-chip media-${job.status}`}>
          {MEDIA_STATUS_LABELS[job.status] ?? job.status}
        </span>
        <span className="muted-text media-kind">
          {job.media_type === 'video' ? '🎬 فيديو' : '🖼 صورة'}
          {job.provider ? ` — ${job.provider}` : ''}
        </span>
      </div>

      {!completed && active && (
        <div className="media-placeholder">
          <div className="chat-typing"><span /><span /><span /></div>
          <span className="muted-text">
            {job.status === 'queued' ? 'في الطابور…' : job.status === 'downloading' ? 'جارٍ تنزيل النتيجة…' : 'قيد التوليد…'}
          </span>
          {job.progress != null && (
            <span className="muted-text">{Math.round(job.progress)}%</span>
          )}
        </div>
      )}

      {completed && job.media_type === 'video' && (
        <video className="media-preview" controls preload="metadata"
          src={mediaArtifactUrl(conversationId, job.output_artifact_id!)} />
      )}
      {completed && job.media_type !== 'video' && (
        <a href={mediaArtifactUrl(conversationId, job.output_artifact_id!)} target="_blank" rel="noreferrer">
          <img className="media-preview" alt="نتيجة الوسائط" loading="lazy"
            decoding="async"
            src={mediaArtifactUrl(conversationId, job.output_artifact_id!)} />
        </a>
      )}

      {failed && (
        <div className="result-box error-box">
          {job.error_message || 'فشل توليد الوسائط'}
        </div>
      )}

      <div className="chat-links">
        {completed && (
          <a className="link-chip file-chip" dir="ltr"
            href={mediaArtifactUrl(conversationId, job.output_artifact_id!)}
            download={job.artifact?.filename ?? undefined}>
            ⬇️ تنزيل النتيجة
          </a>
        )}
        {active && (
          <button className="chat-cancel" onClick={cancel} disabled={busy}>
            {busy ? '…' : 'إلغاء'}
          </button>
        )}
        {TERMINAL_MEDIA_STATUSES.includes(job.status) && (
          <button className="chat-cancel" onClick={retry} disabled={busy}>
            {busy ? '…' : 'إعادة المحاولة'}
          </button>
        )}
      </div>
    </div>
  );
}
