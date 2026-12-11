import { STATUS_LABELS, EXECUTOR_LABELS, type Task } from '../types';

interface Props {
  tasks: Task[];
  loading: boolean;
  onSelect: (task: Task) => void;
}

function formatTime(iso: string | null): string {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleString('ar', { dateStyle: 'short', timeStyle: 'short' });
  } catch {
    return iso;
  }
}

export default function TaskList({ tasks, loading, onSelect }: Props) {
  if (loading && tasks.length === 0) {
    return <p className="empty">جارٍ تحميل المهام…</p>;
  }
  if (tasks.length === 0) {
    return <p className="empty">لا توجد مهام بعد. أرسل مهمتك الأولى من النموذج أعلاه.</p>;
  }
  return (
    <ul className="task-list">
      {tasks.map((task) => (
        <li key={task.id} className={`task-card status-${task.status}`} onClick={() => onSelect(task)}>
          <div className="task-card-head">
            <span className={`badge badge-${task.status}`}>{STATUS_LABELS[task.status]}</span>
            <span className="executor">
              {task.executor ? EXECUTOR_LABELS[task.executor] ?? task.executor : 'لم يُحدَّد المنفّذ'}
            </span>
          </div>
          <p className="task-prompt">{task.prompt}</p>
          <div className="task-card-meta">
            <span>أُنشئت: {formatTime(task.created_at)}</span>
            <span>
              المحاولات: {task.attempt_count}/{task.max_attempts}
            </span>
            {task.drive_link && (
              <a href={task.drive_link} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
                رابط Drive ↗
              </a>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}
