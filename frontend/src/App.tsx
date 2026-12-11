import { useCallback, useEffect, useState } from 'react';
import { fetchDriveStatus, fetchTasks, type DriveStatus } from './api';
import TaskDetails from './components/TaskDetails';
import TaskForm from './components/TaskForm';
import TaskList from './components/TaskList';
import WorkersPanel from './components/WorkersPanel';
import type { Task } from './types';

const POLL_MS = 5000;

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Task | null>(null);
  const [theme, setTheme] = useState<'default' | 'pixel'>(() => {
    return localStorage.getItem('workshop-theme') === 'classic' ? 'default' : 'pixel';
  });
  const [drive, setDrive] = useState<DriveStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.classList.toggle('pixel', theme === 'pixel');
    localStorage.setItem('workshop-theme', theme);
  }, [theme]);

  const refresh = useCallback(async () => {
    try {
      setTasks(await fetchTasks());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'تعذّر الاتصال بالخادم');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    fetchDriveStatus().then(setDrive).catch(() => setDrive(null));
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  return (
    <div className="app">
      <header className="app-header">
        <div>
          <h1>ورشة — workshop</h1>
          <p className="app-tagline">guild of digital artisans — كل طلب يذهب إلى حرفيّ من الورشة</p>
        </div>
        <div className="header-actions">
          {drive && drive.configured && !drive.authorized && (
            <a className="link-button" href="/oauth/drive/start">
              ربط Google Drive
            </a>
          )}
          <button
            className="theme-toggle"
            onClick={() => setTheme(theme === 'pixel' ? 'default' : 'pixel')}
            title="تبديل النمط"
          >
            {theme === 'pixel' ? 'نمط واقعي' : 'نمط ورشة'}
          </button>
        </div>
      </header>

      <WorkersPanel />

      <TaskForm onCreated={refresh} />

      <section className="tasks-section">
        <div className="tasks-head">
          <h2>لوحة الطلبات</h2>
          <button className="link-button" onClick={refresh}>
            تحديث ⟳
          </button>
        </div>
        {error && <p className="form-note error">{error}</p>}
        <TaskList tasks={tasks} loading={loading} onSelect={setSelected} />
      </section>

      {selected && (
        <TaskDetails
          task={selected}
          onChanged={(updated) => {
            setSelected(updated);
            refresh();
          }}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}
