import { useCallback, useEffect, useState } from 'react';
import { createConversation, fetchConversations, type ConversationInfo } from '../api';
import type { Task } from '../types';
import ChatList from './ChatList';
import ChatView from './ChatView';
import TaskDetails from './TaskDetails';
import TaskList from './TaskList';

interface Props {
  tasks: Task[];
  loading: boolean;
  query?: string;
}

export default function ChatsView({ tasks, loading, query = '' }: Props) {
  const [conversations, setConversations] = useState<ConversationInfo[]>([]);
  const [selectedChatId, setSelectedChatId] = useState<string | null>(null);
  const [legacyId, setLegacyId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const list = await fetchConversations();
      const q = query.trim().toLowerCase();
      setConversations(q
        ? list.filter((c) => (c.title + ' ' + c.last_message).toLowerCase().includes(q))
        : list);
    } catch {
      /* transient; next poll retries */
    }
  }, [query]);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  }, [refresh]);

  const newChat = async () => {
    if (creating) return;
    setCreating(true);
    try {
      const conversation = await createConversation();
      await refresh();
      setLegacyId(null);
      setSelectedChatId(conversation.id);
    } catch {
      /* the poll surfaces errors */
    } finally {
      setCreating(false);
    }
  };

  const openChat = (id: string) => {
    setLegacyId(null);
    setSelectedChatId(id);
  };

  const legacyTask = legacyId ? tasks.find((t) => t.id === legacyId) ?? null : null;
  const hasSelection = Boolean(selectedChatId || legacyTask);
  const legacyTasks = tasks.filter((t) => !t.conversation_id);

  return (
    <div className={`chats-layout${hasSelection ? ' has-chat' : ''}`}>
      <section className="col chats-list-col">
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">محادثاتك</h2>
            <button className="primary-btn chat-new" onClick={newChat} disabled={creating}>
              {creating ? '…' : '+ محادثة'}
            </button>
          </div>
          <ChatList conversations={conversations} selectedId={selectedChatId} onSelect={openChat} />
          {legacyTasks.length > 0 && (
            <details className="github-box legacy-box">
              <summary>المهام القديمة ({legacyTasks.length})</summary>
              <TaskList
                tasks={legacyTasks}
                loading={loading}
                onSelect={(id) => { setLegacyId(id); setSelectedChatId(null); }}
              />
            </details>
          )}
        </div>
      </section>

      <section className="col chat-col">
        {legacyTask ? (
          <div className="panel">
            <TaskDetails
              task={legacyTask}
              onChanged={refresh}
              onClose={() => setLegacyId(null)}
            />
          </div>
        ) : selectedChatId ? (
          <div className="panel chat-panel">
            <ChatView
              conversationId={selectedChatId}
              onBack={() => setSelectedChatId(null)}
              onDeleted={() => { setSelectedChatId(null); refresh(); }}
            />
          </div>
        ) : (
          <div className="panel empty-panel">
            <div className="empty-icon">💬</div>
            <p>افتح محادثة أو ابدأ واحدة جديدة — كل رسالة تُنفَّذ وتظهر النتيجة هنا</p>
          </div>
        )}
      </section>
    </div>
  );
}
