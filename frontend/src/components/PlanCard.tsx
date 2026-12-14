import { useEffect, useState } from 'react';
import CopyButton from './CopyButton';
import {
  approveApproval, approvePlan, fetchPlan, fetchRecovery, fetchTaskDiffs,
  rejectPlan, requestResume, reviewDiff,
} from '../api';
import type { DiffInfo, PlanInfo, RecoveryInfo } from '../types';

const KIND_LABELS: Record<string, string> = {
  inspect: '🔍 فحص', modify: '✏️ تعديل ملفات', artifact: '📦 توليد ملف',
  sandbox: '🧪 Sandbox', validate: '✅ تحقق', github_pr: '🔀 Pull Request',
  summarize: '📝 تلخيص', generic: '•',
};

const RISK_LABELS: Record<string, string> = {
  low: 'خطر منخفض', medium: 'خطر متوسط', high: 'خطر مرتفع',
};

export function PlanCard({ taskId, planId, onChanged }: {
  taskId: string; planId: string; onChanged: () => void;
}) {
  const [plan, setPlan] = useState<PlanInfo | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    fetchPlan(planId).then((data) => { if (alive) setPlan(data); }).catch(() => {});
    return () => { alive = false; };
  }, [planId]);

  if (!plan) return null;

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      onChanged();
    } catch { /* ignore */ } finally { setBusy(false); }
  };

  const pending = plan.status === 'awaiting_approval';

  return (
    <div className="plan-card">
      <div className="plan-head">
        <strong>🗺️ {plan.title}</strong>
        <span className={`plan-status plan-${plan.status}`}>{plan.status_label}</span>
      </div>
      <p className="plan-note">{plan.explanation} — {RISK_LABELS[plan.risk] || plan.risk}</p>
      <ol className="plan-steps">
        {plan.steps.map((step) => (
          <li key={step.id}>
            <span className="plan-kind">{KIND_LABELS[step.kind] || step.kind}</span>
            <span className="plan-step-title">{step.title}</span>
            {step.requires_approval && <span className="plan-flag">يحتاج إلى موافقة</span>}
          </li>
        ))}
      </ol>
      {pending && (
        <div className="plan-actions">
          <button className="primary-btn" disabled={busy}
            onClick={() => act(() => approvePlan(plan.id))}>تنفيذ الخطة ✓</button>
          <button className="ghost-btn" disabled={busy}
            onClick={() => act(() => rejectPlan(plan.id))}>رفض ✕</button>
        </div>
      )}
      {plan.status === 'rejected' && <p className="muted-text">تم رفض الخطة — لن يبدأ أي تنفيذ.</p>}
      {!pending && plan.status !== 'rejected' && <RecoveryBox taskId={taskId} onChanged={onChanged} />}
      <DiffBox taskId={taskId} onChanged={onChanged} />
    </div>
  );
}

function RecoveryBox({ taskId, onChanged }: { taskId: string; onChanged: () => void }) {
  const [state, setState] = useState<RecoveryInfo | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    fetchRecovery(taskId).then((data) => { if (alive) setState(data); }).catch(() => {});
    return () => { alive = false; };
  }, [taskId]);

  if (!state || !['failed', 'cancelled', 'interrupted_unknown', 'resumable'].includes(state.state)) {
    return null;
  }
  const resumable = state.can_resume || state.can_restart;

  const resume = async () => {
    setBusy(true);
    try {
      const result = await requestResume(taskId);
      if (result.approval_required) {
        const approval = (result as { approval?: { id: string } }).approval;
        if (approval) {
          await approveApproval(approval.id);
          await requestResume(taskId, approval.id);
        }
      }
      onChanged();
    } catch { /* ignore */ } finally { setBusy(false); }
  };

  return (
    <div className="recovery-box">
      <span className={`recovery-state recovery-${state.state}`}>قابل للاستئناف</span>
      {resumable && (
        <button className="ghost-btn" disabled={busy} onClick={resume}>استئناف ↻</button>
      )}
      {state.github_link && (
        <a className="link-chip" href={state.github_link} target="_blank" rel="noreferrer">GitHub ↗</a>
      )}
    </div>
  );
}

function DiffBox({ taskId, onChanged }: { taskId: string; onChanged: () => void }) {
  const [diffs, setDiffs] = useState<DiffInfo[]>([]);
  const [openFile, setOpenFile] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    fetchTaskDiffs(taskId)
      .then((data) => { if (alive) setDiffs(data.filter((d) => d.files.length > 0)); })
      .catch(() => {});
    return () => { alive = false; };
  }, [taskId]);

  if (diffs.length === 0) return null;

  const act = async (diffId: string, action: 'approve' | 'apply' | 'reject') => {
    try { await reviewDiff(diffId, action); onChanged(); } catch { /* ignore */ }
  };

  return (
    <div className="diff-box">
      {diffs.map((diff) => (
        <div key={diff.id} className="diff-record">
          <div className="diff-head">
            <strong>📋 مراجعة التغييرات</strong>
            <span className={`diff-status diff-${diff.status}`}>
              {diff.status === 'awaiting_review' ? 'يحتاج إلى مراجعة' : diff.status}
            </span>
          </div>
          {diff.files.map((file) => (
            <div className="diff-file" key={file.path}>
              <button className="chat-toggle" onClick={() => setOpenFile(openFile === file.path ? null : file.path)}>
                {openFile === file.path ? '▾' : '▸'}
                <span className={`diff-badge diff-op-${file.operation}`}>
                  {file.operation === 'added' ? 'أُضيف' : file.operation === 'deleted' ? 'حُذف' : file.operation === 'modified' ? 'عُدّل' : 'بدون تغيير'}
                </span>
                <code dir="ltr">{file.path}</code>
                <CopyButton text={file.path} compact label="نسخ المسار" />
                <span className="muted-text">{file.before_size} ← {file.after_size} بايت</span>
              </button>
              {openFile === file.path && (
                file.binary || file.too_large ? (
                  <p className="muted-text">{file.binary ? 'ملف ثنائي — عرض البيانات الوصفية فقط.' : 'الملف كبير جدًا للعرض.'}</p>
                ) : (
                  <>
                    {file.unified_diff && <div className="diff-copy-row"><CopyButton text={file.unified_diff} compact label="نسخ diff" /></div>}
                    <pre dir="ltr" className="diff-view">{file.unified_diff || 'لا توجد تغييرات نصية.'}</pre>
                  </>
                )
              )}
            </div>
          ))}
          <div className="plan-actions">
            <button className="primary-btn" onClick={() => act(diff.id, 'approve')}>اعتماد التغييرات ✓</button>
            <button className="ghost-btn" onClick={() => act(diff.id, 'reject')}>رفض ✕</button>
          </div>
        </div>
      ))}
    </div>
  );
}

export default PlanCard;
