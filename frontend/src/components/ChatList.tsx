import { STATUS_LABELS } from '../types';
import type { ConversationInfo } from '../api';

interface Props {
  conversations: ConversationInfo[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

function timeAgo(ts: number): string {
  const diff = Math.floor((Date.now() - ts * 1000) / 1000);
  if (diff < 60) return 'الآن';
  if (diff < 3600) return `قبل ${Math.floor(diff / 60)} د`;
  if (diff < 86400) return `قبل ${Math.floor(diff / 3600)} س`;
  return new Date(ts * 1000).toLocaleDateString('ar', { day: 'numeric', month: 'short' });
}

export default function ChatList({ conversations, selectedId, onSelect }: Props) {
  if (conversations.length === 0) {
    return <p className="task-list-empty">لا توجد محادثات بعد — ابدأ واحدة جديدة 👆</p>;
  }
  return (
    <div className="task-list chat-list">
      {conversations.map((conversation) => (
        <button
          key={conversation.id}
          className={`task-card chat-card${selectedId === conversation.id ? ' selected' : ''}`}
          onClick={() => onSelect(conversation.id)}
        >
          <div className="task-card-top">
            <span className="task-title">{conversation.title || 'محادثة'}</span>
            <span className={`chat-dot ${conversation.active ? 'active' : conversation.last_status === 'failed' ? 'failed' : 'done'}`} />
          </div>
          {conversation.last_message && (
            <div className="task-sub">{conversation.last_message}</div>
          )}
          <div className="task-card-foot">
            {conversation.last_status && (
              <span className={`status-chip status-${conversation.last_status}`}>
                {STATUS_LABELS[conversation.last_status as keyof typeof STATUS_LABELS] ?? conversation.last_status}
              </span>
            )}
            <span>{timeAgo(conversation.updated_at)}</span>
          </div>
        </button>
      ))}
    </div>
  );
}
