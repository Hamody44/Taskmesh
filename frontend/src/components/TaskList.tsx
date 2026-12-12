import { STATUS_LABELS, EXECUTOR_LABELS, type Task } from '../types';

interface Props {
  tasks: Task[];
  loading: boolean;
  onSelect: (id: string) => void;
}

function titleOf(prompt: string): string {
  const firstLine = (prompt || '').split('\n', 1)[0].trim();
  return firstLine || 'مهمة بدون عنوان';
}

function subtitleOf(prompt: string): string {
  const lines = (prompt || '').split('\n').map((l) => l.trim()).filter(Boolean);
  return lines.length > 1 ? lines.slice(1).join(' ') : '';
}

function shortTime(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const now = Date.now();
  const diff = Math.floor((now - date.getTime()) / 1000);
  if (diff < 60) return 'قبل لحظات';
  if (diff < 3600) return `قبل ${Math.floor(diff / 60)} د`;
  if (diff < 86400) return `قبل ${Math.floor(diff / 3600)} س`;
  return date.toLocaleDateString('ar', { day: 'numeric', month: 'short' });
}

export default function TaskList({ tasks, loading, onSelect }: Props) {
  if (loading && tasks.length === 0) {
    return <p className="task-list-empty">جارٍ التحميل…</p>;
  }
  if (tasks.length === 0) {
    return <p className="task-list-empty">لا توجد مهام بعد — ابدأ بإرسال مهمة من الأعلى.</p>;
  }
  return (
    <div className="task-list">
      {tasks.map((task) => (
        <button
          key={task.id}
          className="task-card"
          onClick={() => onSelect(task.id)}
        >
          <div className="task-card-top">
            <span className="task-title">{titleOf(task.prompt)}</span>
            <span className={`status-chip status-${task.status}`}>{STATUS_LABELS[task.status]}</span>
          </div>
          {subtitleOf(task.prompt) && (
            <div className="task-sub">{subtitleOf(task.prompt)}</div>
          )}
          <div className="task-card-foot">
            <span>{task.executor ? EXECUTOR_LABELS[task.executor] ?? task.executor : '—'}</span>
            <span>·</span>
            <span>{shortTime(task.created_at)}</span>
            {task.drive_link && (
              <>
                <span>·</span>
                <span className="drive-ind">☁️</span>
              </>
            )}
          </div>
        </button>
      ))}
    </div>
  );
}
