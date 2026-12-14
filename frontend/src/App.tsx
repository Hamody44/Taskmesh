import { useCallback, useEffect, useState } from 'react';
import { fetchDriveStatus, fetchProvidersStatus, fetchTasks } from './api';
import type { DriveStatus } from './api';
import type { ProvidersStatus, Task } from './types';
import ChatsView from './components/ChatsView';
import WorkersPanel from './components/WorkersPanel';
import DrivePanel from './components/DrivePanel';
import TerminalPanel from './components/TerminalPanel';
import MemoryPanel from './components/MemoryPanel';
import ToolsPanel from './components/ToolsPanel';
import MonitorPanel from './components/MonitorPanel';

type View = 'chats' | 'providers' | 'drive' | 'terminal' | 'memory' | 'tools' | 'monitor';

const POLL_MS = 5000;

const NAV: { id: View; icon: string; label: string }[] = [
  { id: 'chats', icon: '💬', label: 'المحادثات' },
  { id: 'providers', icon: '⚡', label: 'المزوّدون' },
  { id: 'drive', icon: '☁️', label: 'Drive' },
  { id: 'terminal', icon: '🖥️', label: 'الطرفية' },
  { id: 'memory', icon: '🧠', label: 'ذاكرة المشروع' },
  { id: 'tools', icon: '🧰', label: 'الأدوات' },
  { id: 'monitor', icon: '📈', label: 'المراقبة' },
];

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [view, setView] = useState<View>('chats');
  const [query, setQuery] = useState('');
  const [drive, setDrive] = useState<DriveStatus | null>(null);
  const [providers, setProviders] = useState<ProvidersStatus | null>(null);

  const refresh = useCallback(async () => {
    try {
      const list = await fetchTasks();
      setTasks(list);
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'تعذّر تحميل المحادثات');
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshDrive = useCallback(async () => {
    try {
      setDrive(await fetchDriveStatus());
    } catch {
      setDrive(null);
    }
  }, []);

  const refreshProviders = useCallback(async () => {
    try {
      setProviders(await fetchProvidersStatus());
    } catch {
      setProviders(null);
    }
  }, []);

  useEffect(() => {
    refresh();
    refreshDrive();
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [refresh, refreshDrive]);

  const activeCount = tasks.filter((t) => ['queued', 'running', 'retry_wait', 'sandbox_wait'].includes(t.status)).length;

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-logo">⚙️</div>
          <div>
            <div className="brand-name">Workshop AI</div>
            <div className="brand-sub">ورشة الذكاء الاصطناعي</div>
          </div>
        </div>
        <nav className="side-nav">
          {NAV.map((item) => (
            <button
              key={item.id}
              className={`side-link${view === item.id ? ' active' : ''}`}
              onClick={() => setView(item.id)}
            >
              <span className="side-icon">{item.icon}</span>
              <span>{item.label}</span>
              {item.id === 'chats' && activeCount > 0 && <span className="side-badge">{activeCount}</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <span className="beta-chip">Beta</span>
          <span className="foot-text">Orchestrate better</span>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div className="topbar-title">
            {view === 'chats' && <h1>المحادثات</h1>}
            {view === 'providers' && <h1>حالة المزوّدين</h1>}
            {view === 'drive' && <h1>حفظ النتائج على Drive</h1>}
            {view === 'terminal' && <h1>طرفية بيئة التنفيذ</h1>}
            {view === 'memory' && <h1>ذاكرة المشروع</h1>}
            {view === 'tools' && <h1>أدوات بيئة التنفيذ</h1>}
            {view === 'monitor' && <h1>المراقبة</h1>}
          </div>
          <div className="topbar-actions">
            {view === 'chats' && (
              <input
                className="search"
                type="search"
                placeholder="ابحث في المحادثات…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            )}
            <button className="icon-btn" title="تحديث" onClick={() => { refresh(); refreshDrive(); refreshProviders(); }}>
              ⟳
            </button>
          </div>
        </header>

        {loadError && <div className="banner error">{loadError}</div>}

        {view === 'chats' && <ChatsView tasks={tasks} loading={loading} query={query} />}

        {view === 'providers' && (
          <section className="panel">
            <WorkersPanel providersOverride={providers} />
          </section>
        )}

        {view === 'drive' && (
          <section className="panel">
            <DrivePanel status={drive} onRefresh={refreshDrive} />
          </section>
        )}

        {view === 'terminal' && (
          <section className="panel">
            <TerminalPanel />
          </section>
        )}

        {view === 'memory' && <MemoryPanel />}

        {view === 'tools' && <ToolsPanel />}

        {view === 'monitor' && (
          <section className="panel">
            <MonitorPanel />
          </section>
        )}
      </main>

      <nav className="bottom-nav">
        {NAV.map((item) => (
          <button
            key={item.id}
            className={`bottom-link${view === item.id ? ' active' : ''}`}
            onClick={() => setView(item.id)}
          >
            <span className="side-icon">{item.icon}</span>
            <span>{item.label}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}
