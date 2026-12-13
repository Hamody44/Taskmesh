import { useCallback, useEffect, useMemo, useState } from 'react';
import { fetchDriveStatus, fetchProvidersStatus, fetchTasks } from './api';
import type { DriveStatus } from './api';
import type { ProvidersStatus, Task } from './types';
import TaskForm from './components/TaskForm';
import TaskList from './components/TaskList';
import TaskDetails from './components/TaskDetails';
import WorkersPanel from './components/WorkersPanel';
import DrivePanel from './components/DrivePanel';
import TerminalPanel from './components/TerminalPanel';

type View = 'tasks' | 'providers' | 'drive' | 'terminal';

const POLL_MS = 5000;

const NAV: { id: View; icon: string; label: string }[] = [
  { id: 'tasks', icon: '💬', label: 'المحادثات' },
  { id: 'providers', icon: '⚡', label: 'المزوّدون' },
  { id: 'drive', icon: '☁️', label: 'Drive' },
  { id: 'terminal', icon: '🖥️', label: 'الطرفية' },
];

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [view, setView] = useState<View>('tasks');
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

  const selected = useMemo(
    () => (selectedId ? tasks.find((t) => t.id === selectedId) ?? null : null),
    [tasks, selectedId],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return tasks;
    return tasks.filter((t) => (t.prompt || '').toLowerCase().includes(q));
  }, [tasks, query]);

  const activeCount = tasks.filter((t) => ['queued', 'running', 'retry_wait', 'sandbox_wait'].includes(t.status)).length;

  const onCreated = (task: Task) => {
    setTasks((prev) => [task, ...prev.filter((t) => t.id !== task.id)]);
    setSelectedId(task.id);
    refresh();
  };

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
              onClick={() => { setView(item.id); if (window.innerWidth < 900) setSelectedId(null); }}
            >
              <span className="side-icon">{item.icon}</span>
              <span>{item.label}</span>
              {item.id === 'tasks' && activeCount > 0 && <span className="side-badge">{activeCount}</span>}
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
            {view === 'tasks' && <h1>المحادثات</h1>}
            {view === 'providers' && <h1>حالة المزوّدين</h1>}
            {view === 'drive' && <h1>حفظ النتائج على Drive</h1>}
            {view === 'terminal' && <h1>طرفية بيئة التنفيذ</h1>}
          </div>
          <div className="topbar-actions">
            {view === 'tasks' && (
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

        {view === 'tasks' && (
          <div className={`tasks-layout${selected ? ' has-detail' : ''}`}>
            <section className="col form-col">
              <div className="panel">
                <h2 className="panel-title">محادثة جديدة</h2>
                <TaskForm onCreated={onCreated} />
              </div>
              <div className="panel">
                <div className="panel-head">
                  <h2 className="panel-title">المحادثات {activeCount > 0 && <span className="count-chip">{activeCount} نشطة</span>}</h2>
                </div>
                <TaskList tasks={filtered} loading={loading} onSelect={setSelectedId} />
              </div>
            </section>
            <section className="col detail-col">
              {selected ? (
                <TaskDetails task={selected} onChanged={refresh} onClose={() => setSelectedId(null)} />
              ) : (
                <div className="panel empty-panel">
                  <div className="empty-icon">🛠️</div>
                  <p>اختر محادثة من القائمة لعرض تفاصيلها ونتيجتها</p>
                </div>
              )}
            </section>
          </div>
        )}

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
      </main>

      {selected && (
        <div className="detail-overlay" role="dialog" aria-modal="true">
          <div className="overlay-topbar">
            <button className="icon-btn" onClick={() => setSelectedId(null)} title="رجوع">→</button>
            <span>المحادثة</span>
          </div>
          <TaskDetails task={selected} onChanged={refresh} onClose={() => setSelectedId(null)} />
        </div>
      )}

      <nav className="bottom-nav">
        {NAV.map((item) => (
          <button
            key={item.id}
            className={`bottom-link${view === item.id ? ' active' : ''}`}
            onClick={() => { setView(item.id); setSelectedId(null); }}
          >
            <span className="side-icon">{item.icon}</span>
            <span>{item.label}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}
